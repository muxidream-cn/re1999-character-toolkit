<script setup lang="ts">
/** 识别测试页（/test）：上传图片 / 指定文件夹遍历，纯识别不写库、无审批。 */
import { computed, onMounted, reactive, ref, watch } from "vue"

import { api, errorMessage } from "@/api/client"
import type { FolderScan, FolderImage, TestCacheStats, TestCandidate, TestHead, TestResult } from "@/types/testrun"

type Mode = "upload" | "folder"

interface UploadItem {
  key: string
  name: string
  size: number
  status: "loading" | "done" | "error"
  error?: string
  result?: TestResult
}

interface FolderItem extends FolderImage {
  status: "idle" | "loading" | "done" | "error"
  error?: string
  result?: TestResult
}

const mode = ref<Mode>("upload")
const health = ref<{ judge_source: string; judge_vectors: number; judge_roles: number; threshold: number } | null>(null)
const cacheStats = ref<TestCacheStats | null>(null)

/* ---------------- 上传 ---------------- */
const uploads = ref<UploadItem[]>([])
const uploadKey = ref<string | null>(null)
const uploadError = ref("")
const dragOver = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

/* ---------------- 文件夹 ---------------- */
const folderPath = ref(localStorage.getItem("r1999_test_folder") || "")
const recursive = ref(true)
const scanning = ref(false)
const folderError = ref("")
const folderDir = ref("")
const folderTruncated = ref(false)
const folderItems = ref<FolderItem[]>([])
const folderKey = ref<string | null>(null)
const batchRunning = ref(false)
const stopRequested = ref(false)

const selectedUpload = computed(() => uploads.value.find((u) => u.key === uploadKey.value) ?? null)
const selectedFolder = computed(() => folderItems.value.find((f) => f.path === folderKey.value) ?? null)
const selectedItem = computed<UploadItem | FolderItem | null>(() =>
  mode.value === "upload" ? selectedUpload.value : selectedFolder.value,
)
const result = computed<TestResult | null>(() => selectedItem.value?.result ?? null)
const selectedHeadIndex = ref(0)
watch(result, () => {
  selectedHeadIndex.value = 0
})
const selectedHead = computed<TestHead | null>(() => {
  const r = result.value
  if (!r || !r.heads.length) return null
  return r.heads[selectedHeadIndex.value] ?? r.heads[0] ?? null
})

/** 审批台直达链接：带上图片 id 与头框 id，新标签页打开，保留测试页状态。 */
function reviewUrl(imageId: number, cropId?: number | null): string {
  const q = new URLSearchParams({ image: String(imageId) })
  if (cropId) q.set("crop", String(cropId))
  return `/?${q.toString()}`
}

/* ---------------- 识别逻辑 ---------------- */
function findUpload(key: string): UploadItem | undefined {
  return uploads.value.find((u) => u.key === key)
}
function findFolder(path: string): FolderItem | undefined {
  return folderItems.value.find((f) => f.path === path)
}

async function recognizeFolder(path: string): Promise<void> {
  const it = findFolder(path)
  if (!it || it.status === "loading") return
  it.status = "loading"
  it.error = ""
  try {
    const fd = new FormData()
    fd.append("path", path)
    fd.append("top_k", "5")
    const res = await api<TestResult>("/api/test/folder/recognize", { method: "POST", body: fd })
    const live = findFolder(path)
    if (live) {
      live.result = res
      live.status = "done"
    }
    void refreshCache()
  } catch (e) {
    const live = findFolder(path)
    if (live) {
      live.error = errorMessage(e)
      live.status = "error"
    }
  }
}

function selectFolder(it: FolderItem): void {
  folderKey.value = it.path
  if (it.status === "idle" || it.status === "error") void recognizeFolder(it.path)
}

async function addFiles(list: File[]): Promise<void> {
  const files = list.filter(
    (f) => f.type.startsWith("image/") || /\.(jpe?g|png|webp|bmp|gif)$/i.test(f.name),
  )
  if (!files.length) {
    uploadError.value = "没有可识别的图片文件（支持 jpg/png/webp/bmp/gif）"
    return
  }
  uploadError.value = ""
  for (const f of files) {
    const key = `u_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`
    const item = reactive<UploadItem>({ key, name: f.name, size: f.size, status: "loading" })
    uploads.value.push(item)
    if (!uploadKey.value) uploadKey.value = key
    try {
      const fd = new FormData()
      fd.append("file", f)
      fd.append("top_k", "5")
      const res = await api<TestResult>("/api/test/upload", { method: "POST", body: fd })
      item.result = res
      item.status = "done"
    } catch (e) {
      item.error = errorMessage(e)
      item.status = "error"
    }
    void refreshCache()
  }
}

function openPicker(): void {
  fileInput.value?.click()
}
function onFileChange(e: Event): void {
  const input = e.target as HTMLInputElement
  const files = Array.from(input.files ?? [])
  input.value = ""
  if (files.length) void addFiles(files)
}
function onDrop(e: DragEvent): void {
  dragOver.value = false
  const files = Array.from(e.dataTransfer?.files ?? [])
  if (files.length) void addFiles(files)
}
function clearUploads(): void {
  uploads.value = []
  uploadKey.value = null
  uploadError.value = ""
}

async function scanFolder(): Promise<void> {
  if (!folderPath.value.trim() || scanning.value || batchRunning.value) return
  scanning.value = true
  folderError.value = ""
  try {
    const url = `/api/test/folder/scan?path=${encodeURIComponent(folderPath.value.trim())}&recursive=${recursive.value ? "true" : "false"}`
    const res = await api<FolderScan>(url)
    folderDir.value = res.dir
    folderTruncated.value = res.truncated
    folderItems.value = res.images.map((img) => ({ ...img, status: "idle" }))
    folderKey.value = null
    localStorage.setItem("r1999_test_folder", folderPath.value.trim())
    if (!folderItems.value.length) folderError.value = "文件夹内没有找到图片（jpg/png/webp/bmp/gif）"
  } catch (e) {
    folderError.value = errorMessage(e)
    folderItems.value = []
    folderKey.value = null
  } finally {
    scanning.value = false
    void refreshCache()
  }
}

async function runAll(): Promise<void> {
  if (batchRunning.value || !folderItems.value.length) return
  batchRunning.value = true
  stopRequested.value = false
  try {
    for (const it of folderItems.value) {
      if (stopRequested.value) break
      if (it.status === "done" || it.status === "loading") continue
      if (!folderKey.value) folderKey.value = it.path
      await recognizeFolder(it.path)
    }
  } finally {
    batchRunning.value = false
    stopRequested.value = false
    void refreshCache()
  }
}

async function refreshCache(): Promise<void> {
  try {
    cacheStats.value = await api<TestCacheStats>("/api/test/cache")
  } catch {
    /* 页脚信息，失败忽略 */
  }
}

function switchMode(m: Mode): void {
  if (mode.value === m) return
  if (batchRunning.value) stopRequested.value = true
  mode.value = m
}

/* ---------------- 展示计算 ---------------- */
const folderFinished = computed(
  () => folderItems.value.filter((it) => it.status === "done" || it.status === "error").length,
)
const progressPct = computed(() => {
  const n = folderItems.value.length
  return n ? Math.round((folderFinished.value / n) * 100) : 0
})

const barMax = computed<number>(() => {
  const th = result.value?.threshold ?? health.value?.threshold ?? 0.1785
  const top = selectedHead.value?.candidates?.[0]?.score_raw ?? 0
  return Math.max(0.35, Math.ceil(Math.max(th * 2, top * 1.08) * 20) / 20)
})
const thrPct = computed<number>(() => barPct(result.value?.threshold ?? 0.1785))
function barPct(diff: number): number {
  const m = barMax.value || 1
  return Math.max(0, Math.min(100, (diff / m) * 100))
}

function headPassed(h: TestHead): boolean {
  const top = h.candidates[0]
  const th = result.value?.threshold ?? 0.1785
  return !!top && top.score_raw <= th
}
function headTag(h: TestHead): string {
  const top = h.candidates[0]
  return top
    ? `头${h.head_index + 1} ${top.role_name} 差${top.score_raw.toFixed(3)}`
    : `头${h.head_index + 1} 无候选`
}
function boxStyle(h: TestHead): Record<string, string> {
  return {
    left: h.bbox[0] * 100 + "%",
    top: h.bbox[1] * 100 + "%",
    width: h.bbox[2] * 100 + "%",
    height: h.bbox[3] * 100 + "%",
  }
}
function topOf(r: TestResult | undefined): TestCandidate | null {
  return r?.heads[0]?.candidates?.[0] ?? null
}
function topPassed(r: TestResult | undefined): boolean {
  const top = topOf(r)
  return !!top && !!r && top.score_raw <= r.threshold
}
function rowText(it: { status: string; result?: TestResult }): string {
  if (it.status === "idle") return "未识别"
  if (it.status === "loading") return "识别中…"
  if (it.status === "error") return "失败"
  const r = it.result
  if (!r) return "完成"
  if (!r.n_heads) return "无头框"
  const top = topOf(r)
  return top ? `${r.n_heads} 头 · ${top.role_name} 差${top.score_raw.toFixed(3)}` : `${r.n_heads} 头`
}
function topRoleName(r: TestResult | undefined): string {
  return topOf(r)?.role_name ?? ""
}
function topDiffText(r: TestResult | undefined): string {
  const t = topOf(r)
  return t ? `差${t.score_raw.toFixed(3)}` : ""
}
function retrySelected(): void {
  if (mode.value === "folder" && selectedFolder.value) void recognizeFolder(selectedFolder.value.path)
}
function fmtConf(v: number | null | undefined): string {
  return v == null ? "—" : `${v.toFixed(1)}%`
}
function fmtBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(2)} MB`
}

onMounted(async () => {
  try {
    health.value = await api<{
      judge_source: string
      judge_vectors: number
      judge_roles: number
      threshold: number
    }>("/api/health")
  } catch {
    /* 顶部只做展示 */
  }
  void refreshCache()

  // 支持直达链接：?mode=folder&path=<文件夹>&file=<相对路径> 自动扫描并识别指定图
  const params = new URLSearchParams(window.location.search)
  if (params.get("mode") === "folder") {
    mode.value = "folder"
    const p = params.get("path")
    if (p) folderPath.value = p
    if (folderPath.value.trim()) {
      await scanFolder()
      const file = params.get("file")
      if (file) {
        const it = folderItems.value.find((x) => x.rel_path === file || x.path === file)
        if (it) selectFolder(it)
      }
    }
  }
})
</script>

<template>
  <div class="tp-page">
    <header class="tp-top">
      <div class="tp-brand">识别测试<span class="sub">· 同人图试跑（不写库）</span></div>
      <nav class="tp-tabs">
        <button class="tab" :class="{ on: mode === 'upload' }" @click="switchMode('upload')">
          上传图片
        </button>
        <button class="tab" :class="{ on: mode === 'folder' }" @click="switchMode('folder')">
          文件夹路径
        </button>
      </nav>
      <div v-if="health" class="tp-chips">
        <span class="chip accent">{{ health.judge_source }}</span>
        <span class="chip">{{ health.judge_vectors }} 向量 / {{ health.judge_roles }} 角色</span>
        <span class="chip">阈值 {{ health.threshold.toFixed(4) }}</span>
      </div>
      <div class="spacer"></div>
      <a class="btn ghost" href="/score" target="_blank" rel="noopener">打分明细</a>
      <a class="btn ghost" href="/">返回审批台</a>
    </header>

    <div class="tp-main">
      <!-- ---------------- 左侧：模式面板 + 列表 ---------------- -->
      <aside class="tp-list">
        <!-- 上传模式 -->
        <div v-if="mode === 'upload'" class="side-panel">
          <div
            class="dropzone"
            :class="{ over: dragOver }"
            @click="openPicker"
            @dragover.prevent.stop="dragOver = true"
            @dragleave.prevent.stop="dragOver = false"
            @drop.prevent.stop="onDrop"
          >
            <b>点击选择图片</b> 或把图片拖到这里
            <span>可多选 · 自动逐张识别 · 不写数据库</span>
          </div>
          <input ref="fileInput" type="file" accept="image/*" multiple hidden @change="onFileChange" />
          <div v-if="uploadError" class="side-err">{{ uploadError }}</div>
          <div v-if="uploads.length" class="side-actions">
            <span class="dim">共 {{ uploads.length }} 张</span>
            <button class="btn ghost small" @click="clearUploads">清空列表</button>
          </div>
        </div>

        <!-- 文件夹模式 -->
        <div v-if="mode === 'folder'" class="side-panel">
          <div class="folder-form">
            <input
              v-model="folderPath"
              class="path-input"
              placeholder="粘贴文件夹绝对路径，如 E:\pics\fanart"
              @keyup.enter="scanFolder"
            />
            <label class="chk">
              <input v-model="recursive" type="checkbox" />
              包含子文件夹
            </label>
            <div class="folder-btns">
              <button
                class="btn"
                :disabled="scanning || batchRunning || !folderPath.trim()"
                @click="scanFolder"
              >
                {{ scanning ? "扫描中…" : folderItems.length ? "重新扫描" : "扫描文件夹" }}
              </button>
              <span v-if="folderDir" class="dim small dir-hint" :title="folderDir">
                {{ folderDir }}
              </span>
            </div>
            <div v-if="folderError" class="side-err">{{ folderError }}</div>
            <div v-if="folderTruncated" class="side-warn">
              图片超过 3000 张，仅列出前 3000 张
            </div>
          </div>
          <div v-if="folderItems.length" class="batch-bar">
            <span class="dim">{{ folderFinished }} / {{ folderItems.length }} 已处理</span>
            <button class="btn primary small" :disabled="batchRunning" @click="runAll">
              识别全部
            </button>
            <button v-if="batchRunning" class="btn danger small" @click="stopRequested = true">
              停止
            </button>
          </div>
          <div v-if="folderItems.length" class="progress-line">
            <i :style="{ width: progressPct + '%' }"></i>
          </div>
        </div>

        <!-- 列表 -->
        <div class="list-rows">
          <template v-if="mode === 'upload'">
            <div
              v-for="it in uploads"
              :key="it.key"
              class="lrow"
              :class="{ on: it.key === uploadKey }"
              @click="uploadKey = it.key"
            >
              <div class="lrow-main">
                <span class="lname" :title="it.name">{{ it.name }}</span>
              </div>
              <div class="lrow-badges">
                <span
                  class="b"
                  :class="{ ok: it.status === 'done' && topPassed(it.result), warn: it.status === 'done' && !topPassed(it.result), flag: it.status === 'error' }"
                >
                  {{ topRoleName(it.result) || rowText(it) }}
                </span>
                <span v-if="topOf(it.result)" class="b">{{ topDiffText(it.result) }}</span>
              </div>
              <div v-if="it.status === 'error' && it.error" class="lrow-err" :title="it.error">
                {{ it.error }}
              </div>
            </div>
            <div v-if="!uploads.length" class="list-empty">
              还没有上传图片。<br />选好图片会自动开始识别。
            </div>
          </template>

          <template v-else>
            <div
              v-for="it in folderItems"
              :key="it.path"
              class="lrow"
              :class="{ on: it.path === folderKey }"
              :title="it.rel_path"
              @click="selectFolder(it)"
            >
              <div class="lrow-main">
                <span class="lname">{{ it.rel_path }}</span>
              </div>
              <div class="lrow-badges">
                <span
                  class="b"
                  :class="{
                    ok: it.status === 'done' && it.result?.n_heads !== 0 && topPassed(it.result),
                    warn: it.status === 'done' && (it.result?.n_heads === 0 || !topPassed(it.result)),
                    flag: it.status === 'error',
                  }"
                >
                  {{ it.status === "loading" ? "识别中…" : rowText(it) }}
                </span>
              </div>
              <div v-if="it.status === 'error' && it.error" class="lrow-err" :title="it.error">
                {{ it.error }}
              </div>
            </div>
            <div v-if="!folderItems.length" class="list-empty">
              填写左侧文件夹路径并扫描；<br />点击单张识别，或「识别全部」批量跑。
            </div>
          </template>
        </div>

        <div v-if="cacheStats" class="side-foot">
          临时缓存 <code>{{ cacheStats.dir }}</code><br />
          上传 {{ cacheStats.uploads }} · 裁图 {{ cacheStats.crops }} · {{ fmtBytes(cacheStats.bytes) }}
        </div>
      </aside>

      <!-- ---------------- 中间：图片 + 头框 ---------------- -->
      <section class="tp-center">
        <template v-if="selectedItem">
          <div class="stage-head">
            <b>{{ result?.file_name || selectedItem.name }}</b>
            <template v-if="result">
              <span class="dim">{{ result.width }}×{{ result.height }}</span>
              <span class="badge">头框 {{ result.n_heads }}</span>
              <span class="badge">耗时 {{ result.elapsed_ms }} ms</span>
              <span v-if="result.cached" class="badge blue">缓存命中</span>
            </template>
            <div class="spacer"></div>
            <span class="dim small">仅识别测试，无审批</span>
          </div>

          <div v-if="selectedItem.status === 'error'" class="err-box">
            {{ selectedItem.error || "识别失败" }}
            <button
              v-if="mode === 'folder' && selectedFolder"
              class="btn ghost small retry-btn"
              @click="retrySelected"
            >
              重试
            </button>
          </div>
          <div v-else-if="!result" class="empty-box">
            <div class="spinner"></div>
            正在识别，请稍候…
          </div>
          <template v-else>
            <div class="stage">
              <div class="stage-inner">
                <img :src="result.image_url" :alt="result.file_name" draggable="false" />
                <div class="box-layer">
                  <div
                    v-for="(h, i) in result.heads"
                    :key="h.head_index"
                    class="tbox"
                    :class="[headPassed(h) ? 'ok' : 'warn', { sel: i === selectedHeadIndex }]"
                    :style="boxStyle(h)"
                    :title="`头框 ${h.head_index + 1} · 点击查看候选`"
                    @click="selectedHeadIndex = i"
                  >
                    <span class="ttag">{{ headTag(h) }}</span>
                  </div>
                </div>
              </div>
              <div v-if="!result.heads.length" class="nohead">
                未检出头部，右侧显示整图兜底候选
              </div>
            </div>

            <div class="info-card">
              <div class="ic-row">
                <span class="ic-label">模型口径</span>
                <span class="dim small">
                  {{ result.model.judge_source }} · kNN 每角色最大余弦 · 差异度 = 1 − 余弦 ·
                  阈值 {{ result.threshold.toFixed(4) }}（≤ 阈值判可信命中）
                </span>
              </div>
              <div v-if="result.heads.length" class="ic-row">
                <span class="ic-label">头框（点击切换）</span>
                <div class="chips">
                  <button
                    v-for="(h, i) in result.heads"
                    :key="h.head_index"
                    class="head-pill"
                    :class="[headPassed(h) ? 'ok' : 'warn', { on: i === selectedHeadIndex }]"
                    @click="selectedHeadIndex = i"
                  >
                    头{{ h.head_index + 1 }} · {{ h.candidates[0]?.role_name || "无候选" }} ·
                    差{{ h.candidates[0] ? h.candidates[0].score_raw.toFixed(3) : "—" }}
                  </button>
                </div>
              </div>
            </div>
          </template>
        </template>

        <div v-else class="empty-box big">
          <template v-if="mode === 'upload'">
            <div class="big-title">上传同人图做识别测试</div>
            <div>点击左侧「选择图片」或拖入图片，支持多张；识别过程不写入数据库，也没有审批步骤。</div>
            <div class="dim">也可以切换到「文件夹路径」，直接扫描整个目录批量试跑。</div>
          </template>
          <template v-else>
            <div class="big-title">从本地文件夹批量识别</div>
            <div>左侧粘贴文件夹绝对路径并点击「扫描文件夹」，点击图片即可识别，或点「识别全部」顺序跑完整目录。</div>
            <div class="dim">仅读取图片文件，不修改文件夹内容，也不写入项目数据库。</div>
          </template>
        </div>
      </section>

      <!-- ---------------- 右侧：识别结果 ---------------- -->
      <aside class="tp-detail">
        <div v-if="!result" class="empty-box">选择左侧图片后显示识别结果</div>
        <template v-else>
          <template v-if="selectedHead">
            <div class="det-head">
              <span class="dh-title">头框 {{ selectedHead.head_index + 1 }}</span>
              <span class="pill" :class="headPassed(selectedHead) ? 'ok' : 'warn'">
                {{ headPassed(selectedHead) ? "可信命中" : "超阈值 / 低置信" }}
              </span>
              <span class="pill">面积 {{(selectedHead.area_ratio * 100).toFixed(1)}}%</span>
            </div>
            <div class="det-top">
              <div class="crop-box">
                <img v-if="selectedHead.crop_url" :src="selectedHead.crop_url" alt="head crop" />
                <span v-else class="dim">无裁图</span>
              </div>
              <div class="top1-box">
                <template v-if="selectedHead.candidates[0]">
                  <div class="top1-rank">Top-1</div>
                  <div class="top1-name">{{ selectedHead.candidates[0].role_name }}</div>
                  <div class="top1-id">角色 #{{ selectedHead.candidates[0].role_id }}</div>
                  <div class="top1-score">
                    差异度 <b>{{ selectedHead.candidates[0].score_raw.toFixed(4) }}</b>
                  </div>
                  <div class="dim small">阈值 {{ result.threshold.toFixed(4) }}</div>
                </template>
                <div v-else class="dim">没有候选</div>
              </div>
            </div>

            <div class="sec-title">候选角色（Top-5）</div>
            <div class="cand-list">
              <div
                v-for="(c, idx) in selectedHead.candidates"
                :key="c.role_id"
                class="cand"
                :class="{ passed: c.score_raw <= result.threshold }"
              >
                <div class="cand-head">
                  <span class="crank">#{{ idx + 1 }}</span>
                  <span class="cname">{{ c.role_name }}</span>
                  <span class="cid">#{{ c.role_id }}</span>
                  <span class="spacer"></span>
                  <span class="cdiff">差异 {{ c.score_raw.toFixed(4) }}</span>
                  <span class="cpass" :class="{ ok: c.score_raw <= result.threshold }">
                    {{ c.score_raw <= result.threshold ? "可信命中" : "超阈值" }}
                  </span>
                </div>
                <div class="bar-row">
                  <div class="bar-track">
                    <div class="bar-zone" :style="{ width: thrPct + '%' }"></div>
                    <div
                      class="bar-fill"
                      :class="{ passed: c.score_raw <= result.threshold }"
                      :style="{ width: barPct(c.score_raw) + '%' }"
                    ></div>
                    <i class="bar-thr" :style="{ left: thrPct + '%' }"></i>
                  </div>
                  <span class="bar-val">
                    相似 {{ c.similarity_percent }}% · 置信 {{ fmtConf(c.confidence_percent) }}
                  </span>
                </div>
                <div class="cand-match">
                  <a
                    v-if="c.matched_thumb_url"
                    class="mthumb"
                    :href="c.matched_crop_url || c.matched_thumb_url"
                    target="_blank"
                    rel="noopener"
                    title="匹配到的训练裁图"
                  >
                    <img :src="c.matched_thumb_url" loading="lazy" alt="matched" />
                  </a>
                  <div class="mtext">
                    <template v-if="c.matched_image_id">
                      匹配训练样本：
                      <template v-if="c.matched_crop_id">
                        <a
                          class="review-link"
                          :href="reviewUrl(c.matched_image_id, c.matched_crop_id)"
                          target="_blank"
                          rel="noopener"
                          title="在审批台打开该图并选中此头框"
                        >头框 #{{ c.matched_crop_id }} ↗</a>
                        ·
                      </template>
                      <a
                        class="review-link"
                        :href="reviewUrl(c.matched_image_id)"
                        target="_blank"
                        rel="noopener"
                        title="在审批台打开这张图（不指定头框）"
                      >图 #{{ c.matched_image_id }}</a>
                    </template>
                    <template v-else>
                      匹配：{{ c.matched_image || "—" }}
                    </template>
                  </div>
                  <span v-if="c.tie_count > 1" class="tie">共享×{{ c.tie_count }}</span>
                </div>
              </div>
              <div v-if="!selectedHead.candidates.length" class="empty-box">无候选</div>
            </div>
          </template>

          <div v-else class="empty-box">该图没有检出头框</div>

          <!-- 整图兜底候选 -->
          <details v-if="result.whole_candidates.length" class="whole-box" :open="result.n_heads === 0">
            <summary>整图兜底候选（整图裁剪，不经头框）</summary>
            <div class="whole-list">
              <div v-for="(c, i) in result.whole_candidates" :key="c.role_id" class="whole-row">
                <span class="crank">#{{ i + 1 }}</span>
                <span class="cname">{{ c.role_name }}</span>
                <span class="dim">{{ c.role_id }}</span>
                <span class="spacer"></span>
                <span class="cdiff" :class="{ ok: c.score_raw <= result.threshold }">
                  差 {{ c.score_raw.toFixed(4) }}
                </span>
                <span class="cpass" :class="{ ok: c.score_raw <= result.threshold }">
                  {{ c.score_raw <= result.threshold ? "可信" : "超阈值" }}
                </span>
              </div>
            </div>
          </details>
        </template>
      </aside>
    </div>
  </div>
</template>

<style scoped>
.tp-page {
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
  background: var(--bg);
  color: var(--fg);
  overflow: hidden;
}
.tp-top {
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
.tp-brand {
  font-weight: 600;
  color: var(--accent);
  letter-spacing: 0.5px;
  white-space: nowrap;
}
.tp-brand .sub {
  color: var(--fg-dim);
  font-weight: 400;
  font-size: 12px;
  margin-left: 4px;
}
.tp-tabs {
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
.tp-chips { display: flex; gap: 6px; align-items: center; min-width: 0; overflow: hidden; }
.chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 10px;
  font-size: 11px;
  background: var(--panel2);
  border: 1px solid var(--line);
  color: var(--fg-dim);
  white-space: nowrap;
}
.chip.accent { color: var(--accent); border-color: rgba(212, 162, 76, 0.55); }
.spacer { flex: 1 1 auto; }
.tp-top a.btn { text-decoration: none; }

.tp-main { flex: 1 1 auto; min-height: 0; display: flex; }

/* ---------- 左侧 ---------- */
.tp-list {
  width: 300px;
  flex: 0 0 300px;
  border-right: 1px solid var(--line);
  background: var(--panel);
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.side-panel { padding: 10px 12px; border-bottom: 1px solid var(--line); display: flex; flex-direction: column; gap: 8px; }
.dropzone {
  border: 1.5px dashed #4a5060;
  border-radius: var(--radius);
  background: var(--panel2);
  padding: 16px 10px;
  text-align: center;
  font-size: 13px;
  color: var(--fg);
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 4px;
  transition: border-color 0.15s, background 0.15s;
}
.dropzone b { color: var(--accent); }
.dropzone span { font-size: 11px; color: var(--fg-dim); }
.dropzone:hover, .dropzone.over { border-color: var(--accent); background: rgba(212, 162, 76, 0.1); }
.side-actions { display: flex; align-items: center; justify-content: space-between; font-size: 12px; }
.btn.small { padding: 4px 9px; font-size: 12px; }
.side-err {
  font-size: 12px;
  color: var(--danger);
  background: rgba(217, 83, 79, 0.1);
  border: 1px solid rgba(217, 83, 79, 0.5);
  border-radius: 6px;
  padding: 6px 8px;
  line-height: 1.45;
  word-break: break-all;
}
.side-warn { font-size: 11px; color: var(--warn); }
.folder-form { display: flex; flex-direction: column; gap: 6px; }
.path-input {
  width: 100%;
  padding: 8px 9px;
  border-radius: 6px;
  border: 1px solid var(--line);
  background: var(--panel2);
  color: var(--fg);
  font-size: 12px;
  outline: none;
}
.path-input:focus { border-color: var(--accent); }
.chk { display: flex; align-items: center; gap: 6px; color: var(--fg-dim); font-size: 12px; cursor: pointer; user-select: none; }
.chk input { accent-color: var(--accent); }
.folder-btns { display: flex; align-items: center; gap: 8px; min-width: 0; }
.dir-hint { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0; font-size: 11px; }
.batch-bar { display: flex; align-items: center; gap: 8px; padding: 0 12px 6px; font-size: 12px; }
.batch-bar .dim { flex: 1 1 auto; }
.progress-line { height: 4px; background: var(--panel2); margin: 0 12px 8px; border-radius: 2px; overflow: hidden; }
.progress-line i { display: block; height: 100%; background: var(--ok); transition: width 0.2s; }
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
.lrow-main { min-width: 0; }
.lname { display: block; font-size: 12px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lrow-badges { display: flex; gap: 4px; flex-wrap: wrap; align-items: center; }
.lrow-err { font-size: 11px; color: var(--danger); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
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
.list-empty { padding: 26px 14px; text-align: center; color: var(--fg-dim); font-size: 12px; line-height: 1.8; }
.side-foot {
  padding: 8px 12px;
  border-top: 1px solid var(--line);
  font-size: 10.5px;
  color: var(--fg-dim);
  line-height: 1.6;
  word-break: break-all;
}
.side-foot code { background: var(--panel2); padding: 0 4px; border-radius: 3px; border: 1px solid var(--line); }

/* ---------- 中间 ---------- */
.tp-center { flex: 1 1 auto; min-width: 0; display: flex; flex-direction: column; min-height: 0; overflow-y: auto; }
.stage-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 14px;
  border-bottom: 1px solid var(--line);
  font-size: 12px;
  color: var(--fg-dim);
  flex-wrap: wrap;
  flex: 0 0 auto;
}
.stage-head b { color: var(--fg); font-size: 13px; max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.badge {
  display: inline-block;
  padding: 1px 7px;
  font-size: 11px;
  border-radius: 10px;
  background: var(--panel2);
  color: var(--fg-dim);
  border: 1px solid var(--line);
}
.badge.blue { color: var(--blue); border-color: var(--blue); }
.stage {
  position: relative;
  background: #0e0f12;
  min-height: 300px;
  flex: 1 1 auto;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 14px;
}
.stage-inner { position: relative; display: inline-block; line-height: 0; }
.stage-inner > img { display: block; max-width: 100%; max-height: calc(100vh - 290px); user-select: none; }
.box-layer { position: absolute; inset: 0; }
.tbox {
  position: absolute;
  border: 2px solid var(--warn);
  border-radius: 4px;
  background: rgba(224, 184, 76, 0.07);
  cursor: pointer;
  transition: box-shadow 0.15s, border-color 0.15s;
}
.tbox.ok { border-color: var(--ok); background: rgba(76, 175, 125, 0.09); }
.tbox.sel { border-color: #fff; box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.55); z-index: 4; }
.tbox .ttag {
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
.tbox.ok .ttag { background: var(--ok); color: #0d1a13; }
.nohead { color: var(--fg-dim); font-size: 13px; position: absolute; bottom: 16px; }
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
.ic-label { flex: 0 0 120px; color: var(--fg-dim); padding-top: 2px; }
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
.head-pill.ok { border-color: rgba(76, 175, 125, 0.6); color: var(--ok); }
.head-pill.warn { border-color: rgba(224, 184, 76, 0.6); color: var(--warn); }
.head-pill.on { background: #fff; color: #111; font-weight: 600; border-color: #fff; }
.err-box {
  margin: 12px;
  padding: 10px 12px;
  border: 1px solid var(--danger);
  color: var(--danger);
  background: rgba(217, 83, 79, 0.1);
  border-radius: var(--radius);
  font-size: 12px;
  line-height: 1.5;
  word-break: break-all;
}
.retry-btn { margin-left: 8px; text-decoration: none; }
.empty-box {
  padding: 30px 16px;
  text-align: center;
  color: var(--fg-dim);
  font-size: 13px;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}
.empty-box.big { flex: 1 1 auto; justify-content: center; padding: 40px; line-height: 1.8; }
.big-title { font-size: 18px; color: var(--fg); font-weight: 600; margin-bottom: 4px; }
.spinner {
  width: 26px;
  height: 26px;
  border: 3px solid var(--line);
  border-top-color: var(--accent);
  border-radius: 50%;
  animation: spin 0.9s linear infinite;
}
@keyframes spin { to { transform: rotate(360deg); } }

/* ---------- 右侧 ---------- */
.tp-detail {
  flex: 0 0 clamp(420px, 37vw, 600px);
  border-left: 1px solid var(--line);
  background: var(--panel);
  overflow-y: auto;
  padding: 12px 14px 28px;
  min-height: 0;
}
.det-head { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; margin-bottom: 8px; }
.dh-title { font-weight: 600; font-size: 15px; }
.pill {
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 10px;
  border: 1px solid var(--line);
  background: var(--panel2);
  color: var(--fg-dim);
}
.pill.ok { color: var(--ok); border-color: rgba(76, 175, 125, 0.65); }
.pill.warn { color: var(--warn); border-color: rgba(224, 184, 76, 0.65); }
.det-top { display: flex; gap: 12px; align-items: stretch; margin-bottom: 6px; }
.crop-box {
  flex: 0 0 150px;
  height: 150px;
  background: var(--panel2);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}
.crop-box img { max-width: 100%; max-height: 100%; object-fit: contain; display: block; }
.top1-box {
  flex: 1 1 auto;
  min-width: 0;
  background: var(--panel2);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 9px 11px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  justify-content: center;
}
.top1-rank { font-size: 10px; color: var(--accent); font-weight: 600; letter-spacing: 0.5px; }
.top1-name { font-size: 20px; font-weight: 700; line-height: 1.25; word-break: break-all; }
.top1-id { font-size: 11px; color: var(--fg-dim); }
.top1-score { font-size: 12px; color: var(--fg-dim); margin-top: 3px; }
.top1-score b { color: var(--fg); font-size: 14px; font-variant-numeric: tabular-nums; }
.sec-title { margin: 14px 0 7px; font-size: 13px; font-weight: 600; }
.cand-list { display: flex; flex-direction: column; gap: 8px; }
.cand {
  border: 1px solid var(--line);
  background: var(--panel2);
  border-radius: var(--radius);
  padding: 8px 10px 9px;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.cand.passed { border-color: rgba(76, 175, 125, 0.55); }
.cand-head { display: flex; align-items: baseline; gap: 6px; font-size: 13px; }
.crank { color: var(--fg-dim); font-size: 11px; font-variant-numeric: tabular-nums; }
.cname { font-weight: 600; }
.cid { font-size: 10px; color: var(--fg-dim); }
.cdiff { font-size: 12px; font-variant-numeric: tabular-nums; }
.cdiff.ok { color: var(--ok); }
.cpass { font-size: 11px; padding: 1px 6px; border-radius: 10px; color: var(--warn); border: 1px solid rgba(224, 184, 76, 0.5); white-space: nowrap; }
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
.cand-match { display: flex; gap: 8px; align-items: center; min-width: 0; font-size: 11.5px; }
.mthumb {
  flex: 0 0 40px;
  width: 40px;
  height: 40px;
  border-radius: 5px;
  overflow: hidden;
  background: #111216;
  border: 1px solid var(--line);
  display: block;
}
.mthumb img { width: 100%; height: 100%; object-fit: cover; display: block; }
.mtext { flex: 1 1 auto; min-width: 0; line-height: 1.45; }
.mtext b { font-weight: 600; }
.review-link {
  color: var(--blue);
  text-decoration: none;
  border-bottom: 1px dashed color-mix(in srgb, var(--blue) 55%, transparent);
  font-weight: 600;
  cursor: pointer;
}
.review-link:hover { color: var(--fg); border-bottom-color: var(--fg); }
.tie { font-size: 10px; padding: 1px 5px; border-radius: 3px; background: rgba(224, 184, 76, 0.2); color: var(--warn); flex-shrink: 0; }
.whole-box {
  margin-top: 16px;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  background: var(--panel2);
  padding: 8px 10px;
}
.whole-box summary { cursor: pointer; font-size: 12px; color: var(--fg-dim); user-select: none; }
.whole-box summary:hover { color: var(--fg); }
.whole-list { display: flex; flex-direction: column; gap: 5px; margin-top: 8px; }
.whole-row { display: flex; align-items: baseline; gap: 6px; font-size: 12px; }
.whole-row .cname { font-weight: 500; }
.dim { color: var(--fg-dim); }
.small { font-size: 11px; }

@media (max-width: 1500px) {
  .tp-chips .chip:nth-child(n + 3) { display: none; }
}
</style>
