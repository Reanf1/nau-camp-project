<script setup lang="ts">
import CurrentTimePanel from './components/CurrentTimePanel.vue'
</script>

<template>
  <div class="app-shell">
    <header class="app-header">
      <!-- 沿用参考文件 A 方案的曲线纹样。 -->
      <svg
        class="header-plot"
        viewBox="0 0 500 550"
        preserveAspectRatio="none"
        fill="none"
        stroke="#a7bf6d"
        stroke-width="1.3"
        aria-hidden="true"
      >
        <path
          v-for="line in 40"
          :key="line"
          :d="`M 0 ${170 + (line - 1) * 8} C 100 ${170 + (line - 1) * 9} 100 ${20 + (line - 1) * 5} 224 ${60 + (line - 1) * 5} S 335 ${270 + (line - 1) * 7} 500 ${100 + (line - 1) * 7}`"
        />
      </svg>
      <div class="header-top">
        <div class="brand">
          <span class="brand-badge">AI</span>
          <p class="brand-kicker">南京农业大学 AI 实战训练营</p>
        </div>
        <el-tag class="header-tag" effect="plain">时间接口演示</el-tag>
      </div>
      <div class="hero-copy">
        <h1 class="brand-title"><span>AI 协同开发</span><span>实战训练营</span></h1>
        <p class="brand-sub">Vue 3 + Vite + Element Plus · FastAPI 后端</p>
      </div>
    </header>

    <main class="app-main">
      <CurrentTimePanel />
    </main>

    <footer class="app-footer">
      peixun-demo · 前端通过 <code>/api/v1/time</code> 获取后端时间
    </footer>
  </div>
</template>
