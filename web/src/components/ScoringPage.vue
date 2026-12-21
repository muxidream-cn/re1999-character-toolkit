<script setup lang="ts">
/** 打分可视化页（/score）：留一法总览 + 单图鉴别打分明细。
 *  数据来源 /api/scoring/overview、/api/scoring/image/{id}；缩略图走 /api/scoring/thumb。
 */
import { computed, onMounted, ref } from "vue"
import { api, errorMessage } from "@/api/client"
import type { DirectoryItem, DirectoryResponse } from "@/types/api"
import type {
  ImageScoreResponse,
  OverviewResponse,
  ScoredHead,
  ScoreCandidate,
  ScoreSample,
} from "@/types/scoring"

type View = "inspect" | "overview"

const view = ref<View>("inspect")
const dir = ref<DirectoryItem[]>([])
const overview = ref<OverviewResponse | null>(null)
const loadingOv = ref(false)
const ovError = ref("")
const cacheInfo = ref<{ dir: string; files: number; bytes: number } | null>(null)

async function refreshCache(): Promise<void> {
  try {
    cacheInfo.value = await api<{ dir: string; files: number; bytes: number }>("/api/scoring/cache")
  } catch {
    /* 仅页脚展示，失败忽略 */
  }
}

/* ---------------- 左侧图片列表 ---------------- */
const q = ref("")
const onlyHeads = ref(true)
const filteredAll = computed<DirectoryItem[]>(() => {
  const s = q.value.trim().toLowerCase()
  return dir.value.filter((it) => {
    if (onlyHeads.value && it.n_crops <= 0) return false
    if (!s) return true
    return String(it.id) === s || it.file_name.toLowerCase().includes(s)
  })
})
const filtered = computed<DirectoryItem[]>(() => filteredAll.value.slice(0, 300))

/* ---------------- 单图鉴别 ---------------- */
const imageId = ref<number | null>(null)
const data = ref<ImageScoreResponse | null>(null)
const selectedCropId = ref<number | null>(null)
const excludeSelf = ref(true)
const loadingImg = ref(false)
const imgError = ref("")

const heads = computed<ScoredHead[]>(() => data.value?.heads ?? [])
const selectedHead = computed<ScoredHead | null>(() => {
  const hs = heads.value
  if (!hs.length) return null
  return hs.find((h) => h.crop_id === selectedCropId.value) ?? hs[0] ?? null
})
const score = computed(() => selectedHead.value?.score ?? null)
const model = computed(() => data.value?.model ?? overview.value?.model ?? null)

const scaleMax = computed<number>(() => {
  const th = score.value?.threshold ?? model.value?.threshold ?? 0.1785
  const top = score.value?.candidates?.[0]?.diff ?? 0
  return Math.max(0.35, Math.ceil(Math.max(th * 2, top * 1.08) * 20) / 20)
})
const threshPct = computed<number>(() => barPct(score.value?.threshold ?? 0.1785))

function barPct(diff: number): number {
  const m = scaleMax.value || 1
  return Math.max(0, Math.min(100, (diff / m) * 100))
}

async function loadImage(id: number, preferCropId: number | null = null): Promise<void> {
  imageId.value = id
  loadingImg.value = true
  imgError.value = ""
  try {
    const url =
      `/api/scoring/image/${id}?top_k=8&neighbors=18&exclude_self=${excludeSelf.value ? "true" : "false"}`
    const res = await api<ImageScoreResponse>(url)
    data.value = res
    const want = preferCropId ?? selectedCropId.value
    if (want != null && res.heads.some((h) => h.crop_id === want)) {
      selectedCropId.value = want
    } else {
      selectedCropId.value = res.selected_crop_id
    }
    const u = new URL(window.location.href)
    u.searchParams.set("image", String(id))
    window.history.replaceState(null, "", u.toString())
  } catch (e) {
    imgError.value = errorMessage(e)
  } finally {
    loadingImg.value = false
  }
}

function selectHead(cropId: number): void {
  selectedCropId.value = cropId
}

function onToggleExclude(): void {
  if (imageId.value != null) void loadImage(imageId.value, selectedCropId.value)
}

function pickRandom(): void {
  const pool = dir.value.filter((it) => it.n_crops > 0)
  if (!pool.length) return
  const pick = pool[Math.floor(Math.random() * pool.length)]
  if (pick) void loadImage(pick.id)
}

function boxClass(h: ScoredHead): string {
  const cls = ["sbox"]
  if (h.review_status === "accepted") cls.push(h.non_training ? "nt" : "acc")
  else if (h.review_status === "deleted") cls.push("del")
  else cls.push("pend")
  if (h.crop_id === selectedHead.value?.crop_id) cls.push("sel")
  return cls.join(" ")
}

function boxTag(h: ScoredHead): string {
  if (h.review_status === "deleted") return `#${h.crop_id} 已删除`
  if (h.review_status === "pending") return `#${h.crop_id} 待审`
  return h.assigned_role_name || `#${h.crop_id} 已确认`
}

function candClass(c: ScoreCandidate): string {
  const cls = ["cand-row"]
  if (c.passed) cls.push("passed")
  if (c.role_id === selectedHead.value?.assigned_role_id) cls.push("assigned")
  return cls.join(" ")
}

function evidenceLink(s: ScoreSample): string {
  return s.image_id ? `/image/${s.image_id}` : s.crop_url
}

/* ---------------- 留一法总览 ---------------- */
async function loadOverview(): Promise<void> {
  if (loadingOv.value) return
  loadingOv.value = true
  ovError.value = ""
  try {
    overview.value = await api<OverviewResponse>("/api/scoring/overview")
    void refreshCache()
    window.setTimeout(() => void refreshCache(), 1500)
  } catch (e) {
    ovError.value = errorMessage(e)
  } finally {
    loadingOv.value = false
  }
}

function switchView(v: View): void {
  view.value = v
  if (v === "overview" && !overview.value && !loadingOv.value) void loadOverview()
  const u = new URL(window.location.href)
  if (v === "overview") u.searchParams.set("view", "overview")
  else u.searchParams.delete("view")
  window.history.replaceState(null, "", u.toString())
}

function openExample(imageIdNum: number, cropId: number): void {
  view.value = "inspect"
  const u = new URL(window.location.href)
  u.searchParams.delete("view")
  u.searchParams.set("image", String(imageIdNum))
  window.history.replaceState(null, "", u.toString())
  void loadImage(imageIdNum, cropId)
}

/* ---------------- 直方图几何 ---------------- */
const hist = computed(() => {
  const hs = overview.value?.histogram ?? []
  const W = 780
  const H = 260
  const L = 48
  const R = 16
  const T = 18
  const B = 36
  const plotW = W - L - R
  const plotH = H - T - B
  const max = Math.max(1, ...hs.map((b) => b.correct + b.wrong))
  const bw = plotW / Math.max(1, hs.length)
  const bars = hs.map((b, i) => {
    const hc = (b.correct / max) * plotH
    const hw = (b.wrong / max) * plotH
    const x = L + i * bw
    const yBase = T + plotH
    return {
      x,
      w: Math.max(1, bw - 3),
      xc: x + Math.max(1, bw - 3) / 2,
      yC: yBase - hc,
      hC: hc,
      yW: yBase - hc - hw,
      hW: hw,
      lo: b.lo,
      total: b.correct + b.wrong,
      correct: b.correct,
      wrong: b.wrong,
    }
  })
  const thr = overview.value?.metrics.threshold ?? 0.1785
  const thrX = L + Math.min(1, thr / 0.5) * plotW
  const ticks = [0, 0.1, 0.2, 0.3, 0.4, 0.5].map((v) => ({
    v,
    x: L + (v / 0.5) * plotW,
  }))
  const yTicks = [0, 0.25, 0.5, 0.75, 1].map((f) => ({
    val: Math.round(max * f),
    y: T + plotH - f * plotH,
  }))
  return { W, H, L, T, plotW, plotH, bars, thrX, ticks, yTicks, max }
})

/* ---------------- 格式化 ---------------- */
const cvLabel: Record<string, string> = {
  knn: "kNN（采用）",
  centroid: "质心",
  "lr_C0.1_wnone": "逻辑回归 C=0.1",
  "lr_C0.1_wbalanced": "逻辑回归 C=0.1 类平衡",
  "lr_C1.0_wnone": "逻辑回归 C=1.0",
  "lr_C1.0_wbalanced": "逻辑回归 C=1.0 类平衡",
  "lr_C10.0_wnone": "逻辑回归 C=10",
  "lr_C10.0_wbalanced": "逻辑回归 C=10 类平衡",
}
const cvRows = computed(() => {
  const cv = overview.value?.model.cv ?? model.value?.cv ?? {}
  return Object.entries(cv).map(([k, v]) => ({
    key: k,
    label: cvLabel[k] ?? k,
    ...v,
    best: k === (overview.value?.model.best_model ?? model.value?.best_model ?? "knn"),
  }))
})

function fixed(v: number | null | undefined, d = 4): string {
  return v == null ? "—" : v.toFixed(d)
}
function pct(v: number | null | undefined, d = 1): string {
  return v == null ? "—" : `${(v * 100).toFixed(d)}%`
}
function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(2)} MB`
}
function roleLabel(n: string | null | undefined): string {
  return n || "—"
}
/** 审批台直达链接：带上图片 id 与头框 id，新标签页打开，保留打分页状态。 */
function reviewUrl(id: number, cropId?: number | null): string {
  const q = new URLSearchParams({ image: String(id) })
  if (cropId) q.set("crop", String(cropId))
  return `/?${q.toString()}`
}

onMounted(async () => {
  const params = new URLSearchParams(window.location.search)
  if (params.get("view") === "overview") view.value = "overview"
  try {
    const res = await api<DirectoryResponse>("/api/review/directory")
    dir.value = res.items
  } catch (e) {
    imgError.value = `目录加载失败：${errorMessage(e)}`
  }
  const fromQuery = Number(params.get("image") || 0)
  if (fromQuery > 0) {
    void loadImage(fromQuery)
  } else {
    const first = dir.value.find((it) => it.n_accepted > 0) ?? dir.value.find((it) => it.n_crops > 0)
    if (first) void loadImage(first.id)
  }
  if (view.value === "overview") void loadOverview()
})
</script>

<template>
  <div class="score-page">
    <header class="sp-top">
      <div class="sp-brand">打分明细<span class="sub">· kNN 可视化</span></div>
      <nav class="sp-tabs">
        <button class="tab" :class="{ on: view === 'inspect' }" @click="switchView('inspect')">
          单图鉴别
        </button>
        <button class="tab" :class="{ on: view === 'overview' }" @click="switchView('overview')">
          留一法总览
        </button>
      </nav>
      <div v-if="model" class="sp-chips">
        <span class="chip accent">{{ model.judge_source }}</span>
        <span class="chip">{{ model.n_vectors }} 向量 / {{ model.n_roles }} 角色</span>
        <span class="chip">差异度阈值 {{ fixed(model.threshold) }}</span>
        <span class="chip">{{ model.dim }} 维 · 余弦</span>
      </div>
      <div class="sp-spacer"></div>
      <a class="btn ghost" href="/test" target="_blank" rel="noopener">识别测试</a>
      <a class="btn ghost" href="/">返回审批台</a>
    </header>

    <!-- ================= 单图鉴别 ================= -->
    <div v-if="view === 'inspect'" class="sp-main">
      <aside class="sp-list">
        <div class="list-filter">
          <input v-model="q" placeholder="按图片 id / 文件名搜索" />
          <label class="chk">
            <input v-model="onlyHeads" type="checkbox" />
            仅显示有头框的图
          </label>
          <div class="list-count">
            命中 {{ filteredAll.length }} 张<template v-if="filteredAll.length > 300">，显示前 300</template>
          </div>
        </div>
        <div class="list-rows">
          <div
            v-for="it in filtered"
            :key="it.id"
            class="lrow"
            :class="{ on: it.id === imageId }"
            @click="loadImage(it.id)"
          >
            <div class="lrow-main">
              <span class="lid">#{{ it.id }}</span>
              <span class="lname" :title="it.file_name">{{ it.file_name }}</span>
            </div>
            <div class="lrow-badges">
              <span v-if="it.n_accepted" class="b ok">确 {{ it.n_accepted }}</span>
              <span v-if="it.n_pending" class="b warn">待 {{ it.n_pending }}</span>
              <span v-if="it.n_deleted" class="b">删 {{ it.n_deleted }}</span>
              <span v-if="it.flagged" class="b flag">标</span>
            </div>
          </div>
          <div v-if="!filtered.length" class="list-empty">没有匹配的图片</div>
        </div>
      </aside>

      <section class="sp-center">
        <div class="stage-head">
          <template v-if="data">
            <b>#{{ data.image.image_id }}</b>
            <span class="fname">{{ data.image.file_name }}</span>
            <span class="badge">{{ data.image.source }}</span>
            <span class="badge">{{ data.image.category || "scene" }}</span>
            <span v-if="data.image.flagged" class="badge red">标记</span>
            <span v-if="data.image.deferred" class="badge">待定</span>
            <span class="dim">{{ data.image.width }}×{{ data.image.height }}</span>
          </template>
          <div class="sp-spacer"></div>
          <button class="btn ghost" @click="pickRandom">随机一张</button>
        </div>

        <div v-if="imgError" class="err-box">{{ imgError }}</div>
        <div v-if="loadingImg && !data" class="empty-box">加载中…</div>

        <template v-if="data">
          <div class="stage">
            <div v-if="loadingImg" class="loading-mask">计算中…</div>
            <div class="stage-inner">
              <img :src="data.image.image_url" :alt="data.image.file_name" draggable="false" />
              <div class="box-layer">
                <div
                  v-for="h in heads"
                  :key="h.crop_id"
                  :class="boxClass(h)"
                  :style="{
                    left: h.bbox[0] * 100 + '%',
                    top: h.bbox[1] * 100 + '%',
                    width: h.bbox[2] * 100 + '%',
                    height: h.bbox[3] * 100 + '%',
                  }"
                  :title="`头框 #${h.crop_id} · 点击查看打分`"
                  @click="selectHead(h.crop_id)"
                >
                  <span class="stag">{{ boxTag(h) }}</span>
                </div>
              </div>
            </div>
            <div v-if="!heads.length" class="nohead">该图没有头框</div>
          </div>

          <div class="info-card">
            <div class="ic-row">
              <span class="ic-label">原标注角色（上游角色库）</span>
              <div class="chips">
                <span v-for="r in data.declared_roles" :key="r.role_id" class="chip">
                  {{ r.role_name }} <em>#{{ r.role_id }}</em>
                </span>
                <span v-if="!data.declared_roles.length" class="dim">无</span>
              </div>
            </div>
            <div class="ic-row">
              <span class="ic-label">审批确认角色</span>
              <div class="chips">
                <span v-for="r in data.reviewed_roles" :key="r.role_id" class="chip ok">
                  {{ r.role_name }} <em>#{{ r.role_id }}</em>
                </span>
                <span v-if="!data.reviewed_roles.length" class="dim">无</span>
              </div>
            </div>
            <div class="ic-row">
              <span class="ic-label">头框（点击切换）</span>
              <div class="chips">
                <button
                  v-for="h in heads"
                  :key="h.crop_id"
                  class="head-pill"
                  :class="[
                    h.review_status,
                    { on: h.crop_id === selectedHead?.crop_id, nt: h.non_training },
                  ]"
                  @click="selectHead(h.crop_id)"
                >
                  #{{ h.crop_id }} ·
                  {{ h.review_status === "accepted" ? roleLabel(h.assigned_role_name) : h.review_status === "pending" ? "待审" : "已删除" }}
                  <template v-if="h.non_training"> · 非训练</template>
                </button>
                <span v-if="!heads.length" class="dim">无</span>
              </div>
            </div>
          </div>
        </template>
      </section>

      <aside class="sp-detail">
        <div v-if="!selectedHead" class="empty-box">选择左侧图片查看头框打分明细</div>
        <template v-else>
          <div class="det-head">
            <div class="dh-title">
              <span class="dh-crop">头框 #{{ selectedHead.crop_id }}</span>
              <span class="pill" :class="selectedHead.review_status">
                {{ selectedHead.review_status === "accepted" ? "已确认" : selectedHead.review_status === "pending" ? "待审" : "已删除" }}
              </span>
              <span v-if="selectedHead.non_training" class="pill blue">非训练数据</span>
              <span v-if="selectedHead.detector === 'manual'" class="pill">手动框</span>
              <span v-if="selectedHead.in_train" class="pill ok">在训练集中</span>
              <span v-else class="pill">未入库训练</span>
              <a
                class="btn ghost small det-review"
                :href="reviewUrl(data!.image.image_id, selectedHead.crop_id)"
                target="_blank"
                rel="noopener"
                title="在审批台打开这张图"
              >去审批台 ↗</a>
            </div>
            <div class="dh-sub">
              已确认角色：<b>{{ roleLabel(selectedHead.assigned_role_name) }}</b>
              <template v-if="selectedHead.confidence"> · 置信档 {{ selectedHead.confidence }}</template>
              <template v-if="selectedHead.note"> · 备注 {{ selectedHead.note }}</template>
            </div>
          </div>

          <div class="det-crop">
            <img :src="selectedHead.crop_url" :alt="`crop ${selectedHead.crop_id}`" />
            <label v-if="selectedHead.in_train" class="chk excl">
              <input v-model="excludeSelf" type="checkbox" @change="onToggleExclude" />
              排除自身（留一法，避免拿自己当邻居得 0 差异）
            </label>
          </div>

          <div v-if="selectedHead.score_error" class="err-box">{{ selectedHead.score_error }}</div>

          <template v-if="score">
            <!-- 识别 / 向量信息 -->
            <div class="sec-title">识别与向量信息</div>
            <div class="kv-grid">
              <div><span>向量来源</span><b>{{ score.vector.model }}</b></div>
              <div><span>维度 / 范数</span><b>{{ score.vector.dim }} / {{ fixed(score.vector.norm, 2) }}</b></div>
              <div><span>参与比较向量</span><b>{{ score.stats.n_compared }} 条</b></div>
              <div><span>排除自身</span><b>{{ score.exclude_self ? "是（留一）" : "否" }}</b></div>
              <div><span>最高余弦</span><b>{{ fixed(score.stats.max_cos) }}</b></div>
              <div><span>平均余弦</span><b>{{ fixed(score.stats.mean_cos) }}</b></div>
              <div><span>档位阈值</span><b>{{ fixed(score.threshold) }}（差异度）</b></div>
              <div>
                <span>是否入库训练</span>
                <b>{{ selectedHead.in_train ? "是" : "否" }}</b>
              </div>
            </div>

            <!-- 阈值刻度 -->
            <div class="sec-title">差异度刻度 <em>越小越像；竖线 = 阈值 {{ fixed(score.threshold) }}</em></div>
            <div class="ruler">
              <div class="ruler-track">
                <div class="ruler-zone pass" :style="{ width: threshPct + '%' }"></div>
                <i class="ruler-thr" :style="{ left: threshPct + '%' }"></i>
                <i
                  v-for="c in score.candidates.slice(0, 5)"
                  :key="c.role_id"
                  class="ruler-dot"
                  :class="{ passed: c.passed }"
                  :style="{ left: barPct(c.diff) + '%' }"
                  :title="`#${c.rank} ${c.role_name} 差异 ${fixed(c.diff)}`"
                ></i>
              </div>
              <div class="ruler-ticks">
                <span>0</span>
                <span>{{ fixed(scaleMax / 2, 2) }}</span>
                <span>{{ fixed(scaleMax, 2) }}</span>
              </div>
            </div>

            <!-- Top-K 候选 -->
            <div class="sec-title">
              Top-{{ score.candidates.length }} 候选角色
              <em>每角色取最像训练样本；差异度 = 1 − 余弦</em>
            </div>
            <div class="cand-list">
              <div v-for="c in score.candidates" :key="c.role_id" :class="candClass(c)">
                <div class="cand-head">
                  <span class="crank">#{{ c.rank }}</span>
                  <span class="cname">{{ c.role_name }}</span>
                  <span v-if="c.role_id === selectedHead.assigned_role_id" class="tag ok">已确认</span>
                  <span class="spacer"></span>
                  <span class="cdiff">差异 {{ fixed(c.diff) }}</span>
                  <span class="cpass" :class="{ ok: c.passed }">{{ c.passed ? "可信命中" : "超阈值" }}</span>
                </div>
                <div class="bar-row">
                  <div class="bar-track">
                    <div class="bar-zone" :style="{ width: threshPct + '%' }"></div>
                    <div
                      class="bar-fill"
                      :class="{ passed: c.passed }"
                      :style="{ width: barPct(c.diff) + '%' }"
                    ></div>
                    <i class="bar-thr" :style="{ left: threshPct + '%' }"></i>
                  </div>
                  <span class="bar-val">余弦 {{ fixed(c.cos) }} · 置信 {{ fixed(c.confidence_percent, 1) }}%</span>
                </div>
                <div class="cand-match">
                  <a class="mthumb" :href="c.matched.crop_url" target="_blank" rel="noopener">
                    <img :src="c.matched.thumb_url" loading="lazy" alt="matched" />
                  </a>
                  <div class="mtext">
                    <div>
                      最像训练样本：
                      <a
                        class="review-link"
                        :href="reviewUrl(c.matched.image_id, c.matched.crop_id)"
                        target="_blank"
                        rel="noopener"
                        title="在审批台打开该图并选中此头框"
                      >头框 #{{ c.matched.crop_id }} ↗</a> ·
                      <a
                        class="review-link"
                        :href="reviewUrl(c.matched.image_id)"
                        target="_blank"
                        rel="noopener"
                        title="在审批台打开该图（不指定头框）"
                      >图 #{{ c.matched.image_id }}</a>
                      <span class="dim">{{ c.matched.image_name }}</span>
                    </div>
                    <div class="dim">
                      差异 {{ fixed(c.matched.diff) }} · 余弦 {{ fixed(c.matched.cos) }}
                      <template v-if="c.role_id === selectedHead.assigned_role_id"> · 与已确认角色一致</template>
                    </div>
                  </div>
                  <div class="evidence">
                    <a
                      v-for="ev in c.evidence"
                      :key="ev.crop_id"
                      :href="evidenceLink(ev)"
                      target="_blank"
                      rel="noopener"
                      :title="`头框 #${ev.crop_id} · 图 #${ev.image_id} ${ev.image_name} · 差异 ${fixed(ev.diff)}`"
                    >
                      <img :src="ev.thumb_url" loading="lazy" alt="evidence" />
                      <span>{{ fixed(ev.diff, 3) }}</span>
                    </a>
                  </div>
                </div>
              </div>
              <div v-if="!score.candidates.length" class="empty-box">没有候选（可能被排除自身后无向量）</div>
            </div>

            <!-- 最近训练样本 -->
            <div class="sec-title">
              最近训练样本（用到的图）
              <em>全部 {{ score.stats.n_compared }} 条训练向量中余弦最高的 {{ score.neighbors.length }} 张裁图</em>
            </div>
            <div class="nb-grid">
              <a
                v-for="n in score.neighbors"
                :key="n.crop_id"
                class="nb-card"
                :class="{ hit: n.role_id === selectedHead.assigned_role_id }"
                :href="n.crop_url"
                target="_blank"
                rel="noopener"
                :title="`头框 #${n.crop_id} · 图 #${n.image_id} ${n.image_name}`"
              >
                <div class="nb-img">
                  <img :src="n.thumb_url" loading="lazy" alt="neighbor" />
                  <span class="nb-rank">#{{ n.rank }}</span>
                </div>
                <div class="nb-role">{{ n.role_name }}</div>
                <div class="nb-score">
                  差异 {{ fixed(n.diff) }} · 余弦 {{ fixed(n.cos) }}
                </div>
                <div class="nb-imgid">图 #{{ n.image_id }} · {{ n.image_name || "—" }}</div>
              </a>
            </div>
          </template>
        </template>
      </aside>
    </div>

    <!-- ================= 留一法总览 ================= -->
    <div v-else class="ov-wrap">
      <div v-if="ovError" class="err-box">{{ ovError }}</div>
      <div v-if="loadingOv && !overview" class="empty-box">正在计算留一法打分（3265×3265 余弦，首次约几秒）…</div>

      <template v-if="overview">
        <div class="ov-note">
          <b>口径：</b>{{ overview.model.note }}。留一法（LOO）= 对每条训练裁图排除自身后，
          用 kNN「每角色最大余弦」预测角色，再与审批确认的角色比对；阈值 {{ fixed(overview.metrics.threshold) }}。
          <span class="dim">模型构建于 {{ overview.model.built_at || "—" }} · 标记图裁图 {{ overview.model.flagged_crops }} 条</span>
        </div>

        <div class="metric-grid">
          <div class="metric">
            <span>LOO Top-1 准确率</span>
            <b class="ok">{{ pct(overview.metrics.top1) }}</b>
            <em>{{ overview.metrics.n }} 条训练裁图 / {{ overview.metrics.n_roles }} 角色</em>
          </div>
          <div class="metric">
            <span>LOO Top-3 命中率</span>
            <b>{{ pct(overview.metrics.top3) }}</b>
            <em>前 3 候选含正确角色</em>
          </div>
          <div class="metric">
            <span>过阈值比例</span>
            <b>{{ pct(overview.metrics.passed_rate) }}</b>
            <em>差异度 ≤ {{ fixed(overview.metrics.threshold) }} 的样本</em>
          </div>
          <div class="metric">
            <span>过阈值者准确率</span>
            <b class="ok">{{ pct(overview.metrics.passed_precision) }}</b>
            <em>覆盖了 {{ pct(overview.metrics.passed_coverage_of_correct) }} 的正确样本</em>
          </div>
          <div class="metric">
            <span>差异度中位数 / 均值</span>
            <b>{{ fixed(overview.metrics.diff_median) }}</b>
            <em>均值 {{ fixed(overview.metrics.diff_mean) }} · 越小越像</em>
          </div>
          <div class="metric">
            <span>Top1 与 Top2 余弦间隔</span>
            <b>{{ fixed(overview.metrics.margin_mean) }}</b>
            <em>平均 margin，越大越分得开</em>
          </div>
        </div>

        <div class="ov-cols">
          <div class="card">
            <div class="card-title">差异度分布（LOO）与阈值</div>
            <svg class="hist" :viewBox="`0 0 ${hist.W} ${hist.H}`" role="img" aria-label="差异度分布直方图">
              <g v-for="(t, i) in hist.yTicks" :key="'y' + i">
                <line :x1="hist.L" :x2="hist.L + hist.plotW" :y1="t.y" :y2="t.y" class="grid" />
                <text :x="hist.L - 8" :y="t.y + 4" text-anchor="end" class="axis">{{ t.val }}</text>
              </g>
              <g v-for="(b, i) in hist.bars" :key="'b' + i">
                <rect
                  v-if="b.hC > 0"
                  :x="b.x"
                  :y="b.yC"
                  :width="b.w"
                  :height="b.hC"
                  class="h-correct"
                />
                <rect
                  v-if="b.hW > 0"
                  :x="b.x"
                  :y="b.yW"
                  :width="b.w"
                  :height="b.hW"
                  class="h-wrong"
                />
                <title>
                  [{{ b.lo.toFixed(3) }}, {{ (b.lo + 0.025).toFixed(3) }})：正确 {{ b.correct }} · 错误 {{ b.wrong }}
                </title>
              </g>
              <line :x1="hist.L" :x2="hist.L + hist.plotW" :y1="hist.T + hist.plotH" :y2="hist.T + hist.plotH" class="axis-line" />
              <line
                :x1="hist.thrX"
                :x2="hist.thrX"
                :y1="hist.T"
                :y2="hist.T + hist.plotH"
                class="thr-line"
              />
              <text :x="hist.thrX + 5" :y="hist.T + 12" class="thr-text">
                阈值 {{ fixed(overview.metrics.threshold) }}
              </text>
              <g v-for="t in hist.ticks" :key="'x' + t.v">
                <line :x1="t.x" :x2="t.x" :y1="hist.T + hist.plotH" :y2="hist.T + hist.plotH + 4" class="axis-line" />
                <text :x="t.x" :y="hist.T + hist.plotH + 18" text-anchor="middle" class="axis">
                  {{ t.v.toFixed(2) }}
                </text>
              </g>
              <text :x="hist.L + hist.plotW / 2" :y="hist.H - 4" text-anchor="middle" class="axis">
                差异度 = 1 − 余弦相似度
              </text>
              <g>
                <rect :x="hist.L + hist.plotW - 150" :y="hist.T - 8" width="10" height="10" class="h-correct" />
                <text :x="hist.L + hist.plotW - 135" :y="hist.T + 1" class="axis">正确</text>
                <rect :x="hist.L + hist.plotW - 80" :y="hist.T - 8" width="10" height="10" class="h-wrong" />
                <text :x="hist.L + hist.plotW - 65" :y="hist.T + 1" class="axis">误判</text>
              </g>
            </svg>
          </div>

          <div class="card">
            <div class="card-title">交叉验证对比（训练时选型，仅评估用）</div>
            <table class="tbl">
              <thead>
                <tr><th>方法</th><th>n</th><th>Top-1</th><th>Top-3</th><th>Margin</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in cvRows" :key="r.key" :class="{ best: r.best }">
                  <td>{{ r.label }}</td>
                  <td>{{ r.n }}</td>
                  <td>{{ pct(r.top1) }}</td>
                  <td>{{ pct(r.top3) }}</td>
                  <td>{{ fixed(r.margin, 3) }}</td>
                </tr>
              </tbody>
            </table>
            <div class="dim small">
              {{ overview.model.best_model }} 胜出后写入 review_model 的 embeddings，线上仅加载它做 kNN，不跑其它分类头。
            </div>
          </div>
        </div>

        <div class="ov-cols">
          <div class="card">
            <div class="card-title">常见误判对（真实角色 → 误判角色）</div>
            <table class="tbl">
              <thead>
                <tr><th>真实角色</th><th>误判为</th><th>次数</th></tr>
              </thead>
              <tbody>
                <tr v-for="(c, i) in overview.confusion" :key="i">
                  <td>{{ c.true_role_name }} <em class="dim">#{{ c.true_role_id }}</em></td>
                  <td>{{ c.pred_role_name }} <em class="dim">#{{ c.pred_role_id }}</em></td>
                  <td>{{ c.count }}</td>
                </tr>
              </tbody>
            </table>
            <div v-if="!overview.confusion.length" class="dim">无误判</div>
          </div>

          <div class="card">
            <div class="card-title">表现最弱的角色（样本 ≥ 5）</div>
            <table class="tbl">
              <thead>
                <tr><th>角色</th><th>样本</th><th>Top-1</th><th>错误数</th></tr>
              </thead>
              <tbody>
                <tr v-for="r in overview.worst_roles" :key="r.role_id">
                  <td>{{ r.role_name }} <em class="dim">#{{ r.role_id }}</em></td>
                  <td>{{ r.n }}</td>
                  <td :class="{ bad: r.top1 < 0.7 }">{{ pct(r.top1) }}</td>
                  <td>{{ r.n_wrong }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <div class="card">
          <div class="card-title">
            典型样本
            <em>先列误判（差异度大的在前），再列高差异度但判对的；点击进入单图明细</em>
          </div>
          <div class="ex-grid">
            <button
              v-for="ex in overview.examples"
              :key="ex.crop_id"
              class="ex-card"
              :class="{ wrong: !ex.correct }"
              @click="openExample(ex.image_id, ex.crop_id)"
            >
              <div class="ex-img">
                <img :src="ex.thumb_url" loading="lazy" alt="example" />
                <span class="ex-diff" :class="{ ok: ex.passed }">差 {{ fixed(ex.diff) }}</span>
              </div>
              <div class="ex-line">
                <span class="ex-true">{{ ex.true_role_name }}</span>
                <span v-if="!ex.correct" class="ex-arrow">→ {{ ex.pred_role_name }}</span>
                <span v-else class="ex-ok">✓</span>
              </div>
              <div class="ex-sub">
                图 #{{ ex.image_id }} · 头 #{{ ex.crop_id }}
                <template v-if="ex.top3_accurate && !ex.correct"> · Top3 命中</template>
              </div>
              <div class="ex-top3">
                <span v-for="t in ex.top3" :key="t.role_id" :class="{ tpass: t.passed }">
                  {{ t.role_name }} {{ fixed(t.diff, 3) }}
                </span>
              </div>
            </button>
          </div>
        </div>

        <div class="ov-foot dim small">
          缩略图缓存目录 <code>{{ (cacheInfo ?? overview.cache).dir }}</code>：{{ (cacheInfo ?? overview.cache).files }} 个文件 ·
          {{ fmtBytes((cacheInfo ?? overview.cache).bytes) }}（按需生成，首次浏览时裁剪并缓存，不占仓库）
          <span v-if="imageId"> · 当前实例子图 #{{ imageId }}</span>
        </div>
      </template>
    </div>
  </div>
</template>

<style scoped>
.score-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: var(--bg);
  color: var(--fg);
  overflow: hidden;
}
.sp-top {
  height: 54px;
  flex: 0 0 54px;
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 0 16px;
  background: var(--panel);
  border-bottom: 1px solid var(--line);
  min-width: 0;
}
.sp-brand {
  font-weight: 600;
  color: var(--accent);
  letter-spacing: 0.5px;
  white-space: nowrap;
}
.sp-brand .sub {
  color: var(--fg-dim);
  font-weight: 400;
  font-size: 12px;
  margin-left: 4px;
}
.sp-tabs {
  display: flex;
  gap: 4px;
  background: var(--panel2);
  padding: 3px;
  border-radius: 8px;
  border: 1px solid var(--line);
  flex-shrink: 0;
}
.tab {
  border: none;
  background: transparent;
  color: var(--fg-dim);
  padding: 5px 12px;
  border-radius: 6px;
  cursor: pointer;
  font-size: 13px;
}
.tab:hover { color: var(--fg); }
.tab.on { background: var(--accent); color: #1a1508; font-weight: 600; }
.sp-chips {
  display: flex;
  gap: 6px;
  align-items: center;
  min-width: 0;
  overflow: hidden;
}
.sp-spacer { flex: 1 1 auto; }
.chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 11px;
  background: var(--panel2);
  border: 1px solid var(--line);
  color: var(--fg-dim);
  white-space: nowrap;
}
.chip.accent { color: var(--accent); border-color: rgba(212, 162, 76, 0.55); }
.chip.ok { color: var(--ok); border-color: rgba(76, 175, 125, 0.55); }
.chip em { font-style: normal; opacity: 0.7; }
.sp-top a.btn { text-decoration: none; }

/* ---------- 列表 ---------- */
.sp-main {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
}
.sp-list {
  width: 252px;
  flex: 0 0 252px;
  border-right: 1px solid var(--line);
  background: var(--panel);
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.list-filter {
  padding: 10px 12px;
  border-bottom: 1px solid var(--line);
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
}
.list-filter input[type="text"],
.list-filter input:not([type]) {
  width: 100%;
  padding: 7px 9px;
  border-radius: 6px;
  border: 1px solid var(--line);
  background: var(--panel2);
  color: var(--fg);
  outline: none;
  font-size: 12px;
}
.list-filter input:focus { border-color: var(--accent); }
.chk {
  display: flex;
  align-items: center;
  gap: 6px;
  color: var(--fg-dim);
  font-size: 12px;
  cursor: pointer;
  user-select: none;
}
.chk input { accent-color: var(--accent); }
.list-count { color: var(--fg-dim); font-size: 11px; }
.list-rows { flex: 1 1 auto; overflow-y: auto; min-height: 0; }
.lrow {
  padding: 7px 12px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.04);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 3px;
}
.lrow:hover { background: #262a34; }
.lrow.on { background: rgba(212, 162, 76, 0.14); border-left: 3px solid var(--accent); padding-left: 9px; }
.lrow-main { display: flex; gap: 6px; align-items: baseline; min-width: 0; }
.lid { color: var(--fg-dim); font-size: 11px; flex-shrink: 0; font-variant-numeric: tabular-nums; }
.lname { font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lrow-badges { display: flex; gap: 4px; flex-wrap: wrap; }
.b {
  display: inline-block;
  padding: 0 5px;
  font-size: 10px;
  line-height: 16px;
  border-radius: 3px;
  background: var(--panel2);
  color: var(--fg-dim);
  border: 1px solid var(--line);
}
.b.ok { color: var(--ok); border-color: var(--ok); }
.b.warn { color: var(--warn); border-color: var(--warn); }
.b.flag { color: var(--danger); border-color: var(--danger); }
.list-empty { padding: 24px 12px; text-align: center; color: var(--fg-dim); font-size: 12px; }

/* ---------- 中间图片与信息 ---------- */
.sp-center {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  min-height: 0;
  overflow-y: auto;
}
.stage-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 14px;
  border-bottom: 1px solid var(--line);
  font-size: 12px;
  color: var(--fg-dim);
  flex-wrap: wrap;
}
.stage-head b { color: var(--fg); font-size: 13px; }
.review-link {
  color: var(--blue);
  text-decoration: none;
  border-bottom: 1px dashed color-mix(in srgb, var(--blue) 55%, transparent);
  font-weight: 600;
  cursor: pointer;
}
.review-link:hover { color: var(--fg); border-bottom-color: var(--fg); }
.fname { color: var(--fg); max-width: 280px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.badge {
  display: inline-block;
  padding: 1px 7px;
  font-size: 11px;
  border-radius: 10px;
  background: var(--panel2);
  color: var(--fg-dim);
  border: 1px solid var(--line);
}
.badge.red { color: var(--danger); border-color: var(--danger); }
.stage {
  position: relative;
  background: #0e0f12;
  min-height: 300px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 14px;
  flex: 1 1 auto;
}
.stage-inner {
  position: relative;
  display: inline-block;
  line-height: 0;
}
.stage-inner > img {
  display: block;
  max-width: 100%;
  max-height: calc(100vh - 280px);
  user-select: none;
}
.box-layer { position: absolute; inset: 0; }
.sbox {
  position: absolute;
  border: 2px solid var(--warn);
  border-radius: 4px;
  background: rgba(224, 184, 76, 0.08);
  cursor: pointer;
  transition: box-shadow 0.15s, border-color 0.15s;
}
.sbox.acc { border-color: var(--ok); background: rgba(76, 175, 125, 0.1); }
.sbox.nt { border-color: var(--blue); background: rgba(77, 143, 232, 0.12); }
.sbox.del { border-color: #666; background: rgba(100, 100, 100, 0.12); opacity: 0.4; }
.sbox.sel { border-color: #fff; box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.55); z-index: 4; }
.sbox .stag {
  position: absolute;
  top: -22px;
  left: -2px;
  font-size: 11px;
  line-height: 1.4;
  white-space: nowrap;
  background: var(--warn);
  color: #1a1508;
  padding: 1px 6px;
  border-radius: 3px;
  font-weight: 600;
  pointer-events: none;
}
.sbox.acc .stag { background: var(--ok); color: #0d1a13; }
.sbox.nt .stag { background: var(--blue); color: #07111f; }
.sbox.del .stag { background: #666; color: #ddd; }
.nohead { color: var(--fg-dim); font-size: 13px; }
.loading-mask {
  position: absolute;
  inset: 0;
  z-index: 8;
  background: rgba(14, 15, 18, 0.55);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--fg-dim);
  font-size: 13px;
}
.info-card {
  border-top: 1px solid var(--line);
  padding: 10px 14px 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  background: var(--panel);
  flex: 0 0 auto;
}
.ic-row { display: flex; align-items: flex-start; gap: 10px; font-size: 12px; }
.ic-label { flex: 0 0 170px; color: var(--fg-dim); padding-top: 2px; }
.chips { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.head-pill {
  border: 1px solid var(--line);
  background: var(--panel2);
  color: var(--fg);
  border-radius: 12px;
  padding: 2px 9px;
  font-size: 11px;
  cursor: pointer;
}
.head-pill:hover { border-color: var(--accent); }
.head-pill.accepted { border-color: rgba(76, 175, 125, 0.6); color: var(--ok); }
.head-pill.pending { border-color: rgba(224, 184, 76, 0.6); color: var(--warn); }
.head-pill.deleted { color: var(--fg-dim); opacity: 0.7; }
.head-pill.nt { border-color: rgba(77, 143, 232, 0.7); color: var(--blue); }
.head-pill.on { background: #fff; color: #111; font-weight: 600; border-color: #fff; }

/* ---------- 右侧打分明细 ---------- */
.sp-detail {
  flex: 0 0 clamp(430px, 39vw, 620px);
  border-left: 1px solid var(--line);
  background: var(--panel);
  overflow-y: auto;
  padding: 12px 14px 28px;
  min-height: 0;
}
.det-review {
  margin-left: auto;
  padding: 3px 9px !important;
  font-size: 12px;
  color: var(--blue);
  border-color: rgba(77, 143, 232, 0.55);
}
.det-review:hover:not(:disabled) { color: var(--fg); border-color: var(--blue); background: rgba(77, 143, 232, 0.12); }
.det-head { margin-bottom: 8px; }
.dh-title { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.dh-crop { font-weight: 600; font-size: 15px; }
.pill {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 10px;
  border: 1px solid var(--line);
  background: var(--panel2);
  color: var(--fg-dim);
}
.pill.ok, .pill.accepted { color: var(--ok); border-color: rgba(76, 175, 125, 0.65); }
.pill.pending { color: var(--warn); border-color: rgba(224, 184, 76, 0.65); }
.pill.blue { color: var(--blue); border-color: rgba(77, 143, 232, 0.7); }
.dh-sub { color: var(--fg-dim); font-size: 12px; margin-top: 4px; }
.dh-sub b { color: var(--fg); font-weight: 500; }
.det-crop {
  display: flex;
  align-items: flex-end;
  gap: 12px;
  background: var(--panel2);
  border-radius: var(--radius);
  padding: 10px;
  margin-bottom: 8px;
}
.det-crop img {
  max-height: 190px;
  max-width: 100%;
  border-radius: 4px;
  display: block;
  background: #111216;
}
.det-crop .excl { max-width: 230px; font-size: 11px; line-height: 1.45; align-items: flex-start; }
.det-crop .excl input { margin-top: 2px; }
.sec-title {
  margin: 14px 0 7px;
  font-size: 13px;
  font-weight: 600;
  color: var(--fg);
}
.sec-title em,
.card-title em {
  font-style: normal;
  font-weight: 400;
  font-size: 11px;
  color: var(--fg-dim);
  margin-left: 6px;
}
.kv-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 6px;
}
.kv-grid > div {
  background: var(--panel2);
  border: 1px solid var(--line);
  border-radius: 6px;
  padding: 6px 9px;
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.kv-grid span { font-size: 11px; color: var(--fg-dim); }
.kv-grid b { font-size: 12px; font-weight: 600; font-variant-numeric: tabular-nums; word-break: break-all; }

.ruler { padding: 4px 2px 0; }
.ruler-track {
  position: relative;
  height: 12px;
  background: var(--panel2);
  border: 1px solid var(--line);
  border-radius: 6px;
}
.ruler-zone { position: absolute; left: 0; top: 0; bottom: 0; border-radius: 6px 0 0 6px; background: rgba(76, 175, 125, 0.22); }
.ruler-thr { position: absolute; top: -5px; bottom: -5px; width: 2px; background: var(--ok); }
.ruler-dot {
  position: absolute;
  top: 50%;
  width: 9px;
  height: 9px;
  margin: -5px 0 0 -5px;
  border-radius: 50%;
  background: var(--warn);
  border: 1px solid #111;
  z-index: 2;
}
.ruler-dot.passed { background: var(--ok); }
.ruler-ticks { display: flex; justify-content: space-between; font-size: 10px; color: var(--fg-dim); margin-top: 3px; font-variant-numeric: tabular-nums; }

.cand-list { display: flex; flex-direction: column; gap: 8px; }
.cand-row {
  border: 1px solid var(--line);
  background: var(--panel2);
  border-radius: var(--radius);
  padding: 8px 10px 9px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.cand-row.passed { border-color: rgba(76, 175, 125, 0.55); }
.cand-row.assigned { box-shadow: inset 3px 0 0 var(--ok); }
.cand-head { display: flex; align-items: baseline; gap: 7px; font-size: 13px; }
.crank { color: var(--fg-dim); font-size: 11px; font-variant-numeric: tabular-nums; }
.cname { font-weight: 600; }
.tag.ok { font-size: 10px; padding: 0 5px; border-radius: 3px; background: rgba(76, 175, 125, 0.2); color: var(--ok); }
.cand-head .spacer { flex: 1; }
.cdiff { font-size: 12px; font-variant-numeric: tabular-nums; color: var(--fg); }
.cpass { font-size: 11px; padding: 1px 6px; border-radius: 10px; color: var(--warn); border: 1px solid rgba(224, 184, 76, 0.5); }
.cpass.ok { color: var(--ok); border-color: rgba(76, 175, 125, 0.6); }
.bar-row { display: flex; align-items: center; gap: 8px; }
.bar-track {
  position: relative;
  flex: 1 1 auto;
  height: 10px;
  background: #13151a;
  border-radius: 5px;
  overflow: hidden;
  border: 1px solid rgba(255, 255, 255, 0.05);
}
.bar-zone { position: absolute; left: 0; top: 0; bottom: 0; background: rgba(76, 175, 125, 0.1); }
.bar-fill { position: absolute; left: 0; top: 0; bottom: 0; background: var(--warn); border-radius: 5px 0 0 5px; }
.bar-fill.passed { background: var(--ok); }
.bar-thr { position: absolute; top: -1px; bottom: -1px; width: 1px; background: rgba(255, 255, 255, 0.55); }
.bar-val { flex: 0 0 auto; font-size: 11px; color: var(--fg-dim); font-variant-numeric: tabular-nums; white-space: nowrap; }
.cand-match { display: flex; gap: 8px; align-items: center; min-width: 0; }
.mthumb { flex: 0 0 46px; width: 46px; height: 46px; border-radius: 5px; overflow: hidden; background: #111216; border: 1px solid var(--line); }
.mthumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.mtext { flex: 1 1 auto; min-width: 0; font-size: 11.5px; line-height: 1.45; }
.mtext .dim { font-size: 11px; }
.evidence { display: flex; gap: 4px; flex-shrink: 0; }
.evidence a {
  display: flex;
  flex-direction: column;
  align-items: center;
  text-decoration: none;
  color: var(--fg-dim);
  font-size: 9px;
  gap: 1px;
}
.evidence img {
  width: 38px;
  height: 38px;
  object-fit: cover;
  border-radius: 4px;
  border: 1px solid var(--line);
  display: block;
  background: #111216;
}
.evidence a:hover img { border-color: var(--accent); }

.nb-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(128px, 1fr));
  gap: 8px;
}
.nb-card {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 6px;
  border: 1px solid var(--line);
  border-radius: 7px;
  background: var(--panel2);
  text-decoration: none;
  color: var(--fg);
  transition: border-color 0.15s, transform 0.15s;
  min-width: 0;
}
.nb-card:hover { border-color: var(--accent); transform: translateY(-1px); }
.nb-card.hit { border-color: rgba(76, 175, 125, 0.6); }
.nb-img {
  position: relative;
  height: 88px;
  background: #111216;
  border-radius: 5px;
  overflow: hidden;
  display: flex;
  align-items: center;
  justify-content: center;
}
.nb-img img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }
.nb-rank {
  position: absolute;
  left: 3px;
  top: 3px;
  font-size: 9px;
  background: rgba(0, 0, 0, 0.65);
  color: #fff;
  padding: 0 4px;
  border-radius: 3px;
  line-height: 14px;
}
.nb-role { font-size: 12px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.nb-score { font-size: 10px; color: var(--fg-dim); font-variant-numeric: tabular-nums; }
.nb-imgid { font-size: 10px; color: var(--fg-dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.err-box {
  margin: 12px;
  padding: 10px 12px;
  border: 1px solid var(--danger);
  color: var(--danger);
  background: rgba(217, 83, 79, 0.1);
  border-radius: var(--radius);
  font-size: 12px;
}
.empty-box { padding: 30px 16px; text-align: center; color: var(--fg-dim); font-size: 13px; }
.dim { color: var(--fg-dim); }
.small { font-size: 11px; }

/* ---------- 总览 ---------- */
.ov-wrap {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  padding: 14px 18px 32px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.ov-note {
  font-size: 12.5px;
  color: var(--fg-dim);
  background: var(--panel);
  border: 1px solid var(--line);
  border-left: 3px solid var(--accent);
  border-radius: var(--radius);
  padding: 9px 12px;
  line-height: 1.65;
}
.ov-note b { color: var(--fg); }
.metric-grid {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 10px;
}
.metric {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.metric span { font-size: 11px; color: var(--fg-dim); }
.metric b { font-size: 21px; font-weight: 600; font-variant-numeric: tabular-nums; letter-spacing: 0.2px; }
.metric b.ok { color: var(--ok); }
.metric em { font-style: normal; font-size: 10.5px; color: var(--fg-dim); line-height: 1.35; }
.ov-cols { display: grid; grid-template-columns: 1.15fr 1fr; gap: 12px; align-items: start; }
.card {
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 12px 14px;
  min-width: 0;
}
.card-title { font-weight: 600; font-size: 13px; margin-bottom: 9px; }
.hist { width: 100%; height: auto; display: block; }
.hist .grid { stroke: rgba(255, 255, 255, 0.07); stroke-width: 1; }
.hist .axis-line { stroke: rgba(255, 255, 255, 0.25); stroke-width: 1; }
.hist .axis { fill: var(--fg-dim); font-size: 10.5px; }
.hist .h-correct { fill: var(--ok); opacity: 0.9; }
.hist .h-wrong { fill: var(--danger); opacity: 0.88; }
.hist .thr-line { stroke: #fff; stroke-width: 1.5; stroke-dasharray: 4 3; }
.hist .thr-text { fill: #fff; font-size: 10.5px; }
.tbl { width: 100%; border-collapse: collapse; font-size: 12px; }
.tbl th {
  text-align: left;
  color: var(--fg-dim);
  font-weight: 500;
  font-size: 11px;
  padding: 4px 6px;
  border-bottom: 1px solid var(--line);
}
.tbl td { padding: 5px 6px; border-bottom: 1px solid rgba(255, 255, 255, 0.04); font-variant-numeric: tabular-nums; }
.tbl tr.best td { color: var(--ok); font-weight: 600; background: rgba(76, 175, 125, 0.08); }
.tbl td.bad { color: var(--danger); }
.tbl em { font-style: normal; font-size: 10.5px; }
.ex-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(158px, 1fr));
  gap: 8px;
}
.ex-card {
  text-align: left;
  background: var(--panel2);
  border: 1px solid var(--line);
  border-radius: 7px;
  padding: 6px;
  cursor: pointer;
  color: var(--fg);
  display: flex;
  flex-direction: column;
  gap: 3px;
  font: inherit;
  transition: border-color 0.15s, transform 0.15s;
}
.ex-card:hover { border-color: var(--accent); transform: translateY(-1px); }
.ex-card.wrong { border-color: rgba(217, 83, 79, 0.75); }
.ex-img { position: relative; height: 86px; background: #111216; border-radius: 4px; overflow: hidden; display: flex; align-items: center; justify-content: center; }
.ex-img img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }
.ex-diff {
  position: absolute;
  right: 3px;
  bottom: 3px;
  font-size: 10px;
  background: rgba(0, 0, 0, 0.7);
  padding: 0 4px;
  border-radius: 3px;
  line-height: 15px;
  color: var(--warn);
}
.ex-diff.ok { color: var(--ok); }
.ex-line { font-size: 12px; display: flex; gap: 4px; align-items: baseline; flex-wrap: wrap; }
.ex-true { font-weight: 600; }
.ex-arrow { color: var(--danger); }
.ex-ok { color: var(--ok); }
.ex-sub { font-size: 10px; color: var(--fg-dim); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ex-top3 { font-size: 10px; color: var(--fg-dim); display: flex; gap: 4px; flex-wrap: wrap; }
.ex-top3 span { background: rgba(255, 255, 255, 0.04); padding: 0 3px; border-radius: 3px; }
.ex-top3 span.tpass { color: var(--ok); }
.ov-foot { padding: 2px 2px 0; font-variant-numeric: tabular-nums; }
.ov-foot code {
  background: var(--panel2);
  padding: 1px 5px;
  border-radius: 3px;
  border: 1px solid var(--line);
  font-size: 10.5px;
}

@media (max-width: 1500px) {
  .metric-grid { grid-template-columns: repeat(3, 1fr); }
  .sp-chips .chip:nth-child(n + 3) { display: none; }
}
</style>
