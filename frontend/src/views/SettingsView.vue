<script setup>
import { KeyRound, Layers, LibraryBig, LoaderCircle, MessageSquare, RefreshCw } from "lucide-vue-next";
import { fail, isTeacher, openModal, refreshSystem, releaseModels, s, saveModelSettings } from "../workspace";
</script>

<template>
  <div class="page-heading">
    <div>
      <div class="eyebrow">SYSTEM STATUS</div>
      <h2>运行状态</h2>
      <p>了解当前知识库使用的模型与处理参数。版本 {{ s.system.version || "—" }}</p>
    </div>
    <span class="status-pill" :class="s.system.ready ? 'ready' : 'failed'"
      ><span class="status-dot"></span>{{ s.system.ready ? "全部就绪" : "服务待连接" }}</span
    >
  </div>
  <p v-if="s.system.error" class="inline-error">{{ s.system.error }}</p>
  <section v-if="isTeacher" class="panel model-controls">
    <div class="model-controls-heading">
      <div>
        <h3>模型控制</h3>
        <p>切换回答模型，设置空闲时间，按需释放内存与显存。</p>
      </div>
      <button type="button" class="secondary small" :disabled="!!s.systemBusy" @click="refreshSystem().catch(fail)">
        <RefreshCw :size="14" />刷新状态
      </button>
    </div>
    <form class="model-settings-form" @submit.prevent="saveModelSettings">
      <label for="chat-model"
        >回答模型
        <select id="chat-model" v-model="s.modelForm.chat_model" :disabled="!!s.systemBusy || !s.system.chat_models?.length">
          <option v-for="name in s.system.chat_models" :key="name" :value="name">{{ name }}</option>
        </select>
      </label>
      <label for="keep-alive"
        >空闲驻留时间
        <select id="keep-alive" v-model="s.modelForm.keep_alive" :disabled="!!s.systemBusy">
          <option value="30s">30 秒</option>
          <option value="1m">1 分钟</option>
          <option value="5m">5 分钟</option>
          <option value="10m">10 分钟</option>
        </select>
      </label>
      <button class="primary" type="submit" :disabled="!!s.systemBusy || !s.system.chat_models?.includes(s.modelForm.chat_model)">
        <LoaderCircle v-if="s.systemBusy === 'save'" :size="16" class="spin" />
        <RefreshCw v-else :size="16" />
        {{ s.systemBusy === "save" ? "正在保存" : "切换并保存" }}
      </button>
    </form>
    <p class="model-settings-help">
      保存后用于新的问答与实验；已开始的任务继续使用原模型。每次推理结束后按所选时间自动卸载，下次使用时重新加载。
    </p>
    <div class="model-release-row">
      <p>问答结束后可以立即释放模型。课程资料、向量索引和嵌入缓存会保留。</p>
      <button type="button" class="secondary" :disabled="!!s.systemBusy || !s.system.running?.length" @click="releaseModels">
        <LoaderCircle v-if="s.systemBusy === 'release'" :size="16" class="spin" />
        <Layers v-else :size="16" />
        {{ s.systemBusy === "release" ? "正在释放" : "释放模型" }}
      </button>
    </div>
  </section>
  <div class="system-grid">
    <article class="panel">
      <MessageSquare :size="25" /><span>回答生成模型</span><strong>{{ s.system.chat_model }}</strong>
      <p>本地 Ollama · 温度 0 · 固定随机种子 42</p>
    </article>
    <article class="panel">
      <Layers :size="25" /><span>文本嵌入模型</span><strong>{{ s.system.embedding_model }}</strong>
      <p>中文语义向量 · 课程范围过滤</p>
    </article>
    <article class="panel">
      <LibraryBig :size="25" /><span>向量与业务存储</span><strong>{{ s.system.vector_database }} + {{ s.system.business_database }}</strong>
      <p>本地持久化 · 版本隔离 · 证据快照</p>
    </article>
  </div>
  <section class="panel parameters">
    <h3>知识处理与检索参数</h3>
    <dl>
      <div><dt>分块长度上限</dt><dd>{{ s.system.chunk_size }} 字符</dd></div>
      <div><dt>固定窗口重叠</dt><dd>{{ s.system.chunk_overlap }} 字符</dd></div>
      <div><dt>最终证据预算</dt><dd>{{ s.system.context_budget }} 字符</dd></div>
      <div><dt>语义检索最低相似度</dt><dd>{{ s.system.min_similarity }}</dd></div>
      <div><dt>BM25 关键词覆盖门槛</dt><dd>{{ s.system.bm25_min_coverage }}</dd></div>
      <div><dt>检索与融合</dt><dd>Top 5 · 候选 20 · RRF k = 60</dd></div>
      <div>
        <dt>Cross-Encoder 重排序</dt>
        <dd>
          <template v-if="!s.system.rerank?.enabled">未启用（RAGQA_ENABLE_RERANK）</template>
          <template v-else-if="s.system.rerank.loaded">{{ s.system.rerank.model }} · 候选 {{ s.system.rerank.candidates }}</template>
          <template v-else>已启用但未加载：{{ s.system.rerank.error }}</template>
        </dd>
      </div>
      <div><dt>多轮对话上下文</dt><dd>最近 {{ s.system.history_turns }} 轮</dd></div>
      <div><dt>单份资料上限</dt><dd>{{ s.system.max_upload_mb }} MB</dd></div>
      <div>
        <dt>资料格式</dt>
        <dd>PDF / PPTX / DOCX / Markdown / TXT{{ s.system.libreoffice ? " / PPT（LibreOffice 转换）" : "" }}</dd>
      </div>
      <div><dt>扫描页 OCR</dt><dd>{{ s.system.ocr_enabled ? "RapidOCR 本地识别" : "未启用" }}</dd></div>
    </dl>
  </section>
  <section class="panel parameters">
    <h3>实际推理设备</h3>
    <dl>
      <div v-for="model in s.system.running" :key="model.name">
        <dt>{{ model.name }}</dt>
        <dd>
          <span class="status-pill" :class="model.gpu_percent === 100 ? 'ready' : 'failed'">{{ model.gpu_percent }}% GPU</span>
          · {{ (model.size_vram / 1024 ** 3).toFixed(2) }} GB 显存
          <small class="model-expiry">空闲自动释放：{{ new Date(model.expires_at).toLocaleTimeString("zh-CN") }}</small>
        </dd>
      </div>
      <div v-if="!s.system.running?.length"><dt>模型尚未加载</dt><dd>首次提问时加载</dd></div>
    </dl>
    <p class="muted parameters-note">相同文本复用持久化嵌入缓存；课程更新时刷新关键词索引。模型设备状态来自 Ollama 实际显存分配。</p>
  </section>
  <section class="panel account-panel">
    <div>
      <h3>账号安全</h3>
      <p>{{ s.user.name }}（{{ s.user.username }}）· {{ isTeacher ? "教师" : "学生" }}</p>
    </div>
    <button class="secondary" @click="openModal('password')"><KeyRound :size="15" /> 修改密码</button>
  </section>
</template>
