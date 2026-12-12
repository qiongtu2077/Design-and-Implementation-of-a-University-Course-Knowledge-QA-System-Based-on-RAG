<script setup>
import { computed } from "vue";
import {
  ArrowRight,
  BookOpen,
  Check,
  ClipboardCheck,
  KeyRound,
  MessageCircle,
  Pencil,
  School,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-vue-next";
import {
  changePassword,
  course,
  createCourse,
  deleteCourse,
  removeDocument,
  reviewFeedback,
  s,
  submitFeedback,
  updateCourse,
} from "../workspace";
import { deleteConversation } from "../features/ask";
import { answeredCount, deleteQuiz, submitQuiz } from "../features/quiz";
import { createClass, deleteClass, leaveClass, removeMember } from "../features/classes";
import { deleteExperiment } from "../features/experiments";

const TITLES = {
  course: "创建课程",
  "course-edit": "编辑课程",
  "course-delete": "删除课程",
  feedback: "提交反馈",
  review: "审核反馈",
  delete: "删除资料",
  password: "修改密码",
  "conversation-delete": "删除对话",
  "quiz-submit": "交卷",
  "quiz-delete": "删除练习",
  "class-create": "创建班级",
  "class-delete": "删除班级",
  "member-remove": "移出学生",
  "class-leave": "退出班级",
  "experiment-delete": "删除实验",
};
const unanswered = computed(() => (s.quiz ? s.quiz.items.length - answeredCount.value : 0));
</script>

<template>
  <div v-if="s.modal" class="modal-backdrop" @click.self="s.modal = ''">
    <section class="modal" role="dialog" aria-modal="true" :aria-label="TITLES[s.modal]">
      <button class="icon-button modal-close" aria-label="关闭弹窗" @click="s.modal = ''"><X :size="19" /></button>

      <form v-if="s.modal === 'course'" @submit.prevent="createCourse">
        <span class="modal-icon"><BookOpen :size="24" /></span>
        <h2>创建一个课程空间</h2>
        <p>上传资料，让课程拥有自己的知识库。</p>
        <label>课程名称<input v-model="s.courseForm.name" required maxlength="100" placeholder="例如：数据库原理" /></label
        ><label>课程代码<input v-model="s.courseForm.code" required maxlength="30" placeholder="例如：CS-DB-01" /></label
        ><label>课程介绍<textarea v-model="s.courseForm.description" maxlength="1000" rows="3" placeholder="简要介绍课程内容" /></label
        ><button class="primary full-width">创建课程 <ArrowRight :size="16" /></button>
      </form>

      <form v-else-if="s.modal === 'course-edit'" @submit.prevent="updateCourse">
        <span class="modal-icon"><Pencil :size="22" /></span>
        <h2>编辑课程信息</h2>
        <p>课程代码 {{ course?.code }} 不可修改。</p>
        <label>课程名称<input v-model="s.courseEdit.name" required maxlength="100" /></label
        ><label>课程介绍<textarea v-model="s.courseEdit.description" maxlength="1000" rows="3" /></label
        ><button class="primary full-width">保存修改 <Check :size="16" /></button>
      </form>

      <form v-else-if="s.modal === 'course-delete'" @submit.prevent="deleteCourse">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>删除课程“{{ course?.name }}”？</h2>
        <p>
          将删除课程下的全部资料文件、向量索引、班级与实验记录，且无法恢复。学生的历史问答、对话与练习记录保留当时的证据快照。
        </p>
        <label
          >输入课程代码 <strong>{{ course?.code }}</strong> 确认<input v-model="s.deleteConfirm" required autocomplete="off"
        /></label>
        <div class="modal-actions">
          <button type="button" class="secondary" @click="s.modal = ''">保留课程</button
          ><button class="danger-button filled" :disabled="s.deleteConfirm !== course?.code">确认删除</button>
        </div>
      </form>

      <form v-else-if="s.modal === 'feedback'" @submit.prevent="submitFeedback">
        <span class="modal-icon"><MessageCircle :size="24" /></span>
        <h2>{{ s.feedbackRating > 0 ? "这个回答帮到你了吗？" : "告诉我们哪里需要改进" }}</h2>
        <p>意见将由任课教师审核，用于完善资料与测试问题。</p>
        <label
          >补充说明<textarea
            v-model="s.feedbackComment"
            rows="4"
            maxlength="1000"
            placeholder="例如：希望补充具体例子，或说明哪一处与教材不一致…"
        /></label>
        <button class="primary full-width">提交反馈 <ArrowRight :size="16" /></button>
      </form>

      <form v-else-if="s.modal === 'review'" @submit.prevent="reviewFeedback">
        <span class="modal-icon"><ShieldCheck :size="24" /></span>
        <h2>审核学习反馈</h2>
        <p>审核记录不会自动修改可信知识库。</p>
        <label
          >处理结果<select v-model="s.review.status">
            <option value="resolved">已处理 / 已采纳</option>
            <option value="dismissed">已说明 / 不采纳</option>
          </select></label
        ><label
          >处理说明<textarea v-model="s.review.reply" required rows="4" maxlength="1000" placeholder="记录核查结果与具体处理方式"
        /></label>
        <button class="primary full-width">保存审核结果 <Check :size="16" /></button>
      </form>

      <div v-else-if="s.modal === 'delete'">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>删除这份课程资料？</h2>
        <p>将删除“{{ s.drawer?.name }}”的所有原文件、版本和检索索引。已有问答的证据快照仍会保留。</p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">保留资料</button
          ><button class="danger-button filled" @click="removeDocument">确认删除</button>
        </div>
      </div>

      <form v-else-if="s.modal === 'password'" @submit.prevent="changePassword">
        <span class="modal-icon"><KeyRound :size="22" /></span>
        <h2>修改密码</h2>
        <p>修改后，其他设备上的登录会话将失效。</p>
        <label
          >原密码<input v-model="s.passwordForm.old_password" type="password" required autocomplete="current-password"
        /></label>
        <label
          >新密码<input
            v-model="s.passwordForm.new_password"
            type="password"
            required
            minlength="6"
            maxlength="128"
            autocomplete="new-password"
            placeholder="至少 6 位"
        /></label>
        <label
          >确认新密码<input v-model="s.passwordForm.confirm" type="password" required minlength="6" autocomplete="new-password"
        /></label>
        <button class="primary full-width">保存新密码 <Check :size="16" /></button>
      </form>

      <div v-else-if="s.modal === 'conversation-delete'">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>删除对话“{{ s.target?.title }}”？</h2>
        <p>只删除对话分组，其中的 {{ s.target?.turns }} 次问答仍保留在问答记录中，证据快照不受影响。</p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">取消</button
          ><button class="danger-button filled" @click="deleteConversation">删除对话</button>
        </div>
      </div>

      <div v-else-if="s.modal === 'quiz-submit'">
        <span class="modal-icon"><ClipboardCheck :size="24" /></span>
        <h2>确认交卷？</h2>
        <p>
          {{ unanswered ? `还有 ${unanswered} 道题未作答，未作答按 0 分计。` : "所有题目均已作答。" }}
          交卷后客观题立即判分，主观题由本地模型批改，完成后可查看答案与解析。
        </p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">继续作答</button
          ><button class="primary" :disabled="s.quizBusy" @click="submitQuiz">交卷</button>
        </div>
      </div>

      <div v-else-if="s.modal === 'quiz-delete'">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>删除这份练习？</h2>
        <p>“{{ s.target?.topic }}”的题目、作答与批改结果将一并删除，班级学情中的对应数据也会移除。</p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">保留</button
          ><button class="danger-button filled" @click="deleteQuiz">删除练习</button>
        </div>
      </div>

      <form v-else-if="s.modal === 'class-create'" @submit.prevent="createClass">
        <span class="modal-icon"><School :size="22" /></span>
        <h2>创建授课班级</h2>
        <p>学生凭加入码入班；同一学生在同一门课程只能加入一个班级。</p>
        <label>班级名称<input v-model="s.classForm.name" required maxlength="50" placeholder="例如：计科2301班" /></label>
        <label
          >加入码（选填）<input
            v-model="s.classForm.code"
            minlength="4"
            maxlength="20"
            pattern="[A-Za-z0-9_\-]+"
            placeholder="留空自动生成，4–20 位字母数字"
        /></label>
        <button class="primary full-width">创建班级 <ArrowRight :size="16" /></button>
      </form>

      <div v-else-if="s.modal === 'class-delete'">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>删除“{{ s.target?.name }}”？</h2>
        <p>班级与成员关系将被删除，加入码失效；学生的练习记录保留。</p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">保留班级</button
          ><button class="danger-button filled" @click="deleteClass">删除班级</button>
        </div>
      </div>

      <div v-else-if="s.modal === 'member-remove'">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>将 {{ s.target?.name }} 移出班级？</h2>
        <p>该学生的练习记录保留，但不再计入本班学情；之后可凭加入码重新入班。</p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">取消</button
          ><button class="danger-button filled" @click="removeMember">移出</button>
        </div>
      </div>

      <div v-else-if="s.modal === 'class-leave'">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>退出“{{ s.target?.class_name }}”？</h2>
        <p>退出后你的练习不再计入该班学情，历史记录保留；可凭加入码重新加入。</p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">取消</button
          ><button class="danger-button filled" @click="leaveClass">退出班级</button>
        </div>
      </div>

      <div v-else-if="s.modal === 'experiment-delete'">
        <span class="modal-icon danger"><Trash2 :size="24" /></span>
        <h2>删除这次实验记录？</h2>
        <p>“{{ s.target?.name }}”的逐题结果与评分将一并删除，且无法恢复。建议先导出完整 JSON 与评分表。</p>
        <div class="modal-actions">
          <button class="secondary" @click="s.modal = ''">保留</button
          ><button class="danger-button filled" @click="deleteExperiment">删除实验</button>
        </div>
      </div>

      <p v-if="s.error" class="inline-error" role="alert">{{ s.error }}</p>
    </section>
  </div>
</template>
