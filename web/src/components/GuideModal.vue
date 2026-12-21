<script setup lang="ts">
defineProps<{ isOpen: boolean }>()
const emit = defineEmits<{ (e: "close"): void }>()

/** 框选规则。判据统一：框里的内容能不能让你认出这个角色。 */
const rules = [
  {
    title: "总判据",
    tone: "key",
    items: [
      "框里的内容能让你认出这个角色就框；认不出就删。",
      "只框身份特征所在区域，尽量不要整图、不要背景。",
      "多人同框时，每个角色单独框一个，别把整张图标给多个角色。",
    ],
  },
  {
    title: "按钮说明",
    tone: "plain",
    items: [
      "标记 F：有框认不出，需要重审的。",
      "待定 Q：拿不准先放着。",
      "重置 R：将整张图的审批数据还原为默认状态。",
      "添加框选 N：在大图上点击后拖拽出角色选择框(确认后保存)。",
      "修改位置 M：对当前激活的角色选择框进行位置修改(确认后保存)。",
      "删除框选 X：未知角色不能加入训练集。",
      "非训练数据 Z：角色没有带眼部的正脸/侧脸、难以认出、太小或模糊，不能加入训练集(确认后保存)。",
      "确认 C：对角色框进行添加、修改或标记后，需要确认才能临时保存。",
      "完成审批 空格：整张图审批完成后，完成审批才会录入数据库。",
    ],
  },
  {
    title: "人类角色",
    tone: "ok",
    items: [
      "框正脸，带上发型和少量肩部；CCIP 主要靠脸判别。",
      "只有后脑勺、没有正脸，框完后选择「非训练数据」。",
      "低头/头发遮脸/玻璃反光：看得清眼睛就框，看不清就选择「非训练数据」。",
    ],
  },
  {
    title: "物件 / 拟物（没有面部）",
    tone: "warn",
    items: [
      "框物件整体，不要框一个小局部当「头」。",
      "代表：APPLe（苹果）、诺拉（冰箱）、门、宽檐帽、无线电小姐、斯普特尼克、含章鼎、哒哒达利（玩具马）。",
    ],
  },
  {
    title: "动物 / 人形异头",
    tone: "warn",
    items: [
      "框头或头部特征——头就是身份。",
      "代表：皮克勒斯（狗）、格林杜尔（狮鹫）、嚼嚼松果（松鼠）、尼克·波顿（驴头）、乌尔里希（玻璃缸头）、卡戎（蒙面/羽毛头）。",
    ],
  },
  {
    title: "有人脸，按正常脸框",
    tone: "plain",
    items: [
      "这些角色不影响识别：葛天、诺谛卡（狮身人面）、阿莱夫（覆面）、先驱者（泥像）、弄臣（小丑脸）、爱宠（稻草人）、露西（机器脸 + 人形脸）。",
    ],
  },
]
</script>

<template>
  <div v-show="isOpen" class="modal-mask" @click.self="emit('close')">
    <div class="modal">
      <div class="modal-head">
        <div class="modal-title">框选说明</div>
        <button class="btn ghost" @click="emit('close')">关闭 <kbd>Esc</kbd></button>
      </div>
      <div class="modal-body">
        <p class="modal-lead">
          目的：让每个框都能被认出是谁。框错一次，就会给角色塞进一个低质量参考，拖累后续全部识别。
        </p>
        <section v-for="r in rules" :key="r.title" class="rule-block" :class="r.tone">
          <h3>{{ r.title }}</h3>
          <ul>
            <li v-for="(item, i) in r.items" :key="i">{{ item }}</li>
          </ul>
        </section>
      </div>
    </div>
  </div>
</template>
