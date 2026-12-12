<script setup>
import { computed } from "vue";
import { ArrowUpRight, Copy, LoaderCircle, Plus, School, Trash2, UserMinus, Users, X } from "lucide-vue-next";
import { canManage, course, navigate, notify, openModal, s } from "../workspace";
import { joinClass, openStudent, selectClass } from "../features/classes";
import { openQuiz } from "../features/quiz";
import RankedBars from "../components/charts/RankedBars.vue";
import StatTile from "../components/charts/StatTile.vue";
import { QUESTION_TYPES, STATUSES, date, percent, score } from "../lib/format";

const analytics = computed(() => s.analytics);
const currentClass = computed(() => s.classes.find((item) => item.id === s.classId));

/** 知识点得分率排行（薄弱知识点用状态色并带标签）。 */
const pointRows = computed(() =>
  (analytics.value?.knowledge_points || []).map((point) => ({
    key: point.knowledge_point,
    label: point.knowledge_point,
    value: point.score_rate,
    display: percent(point.score_rate, 0),
    flag: point.weak,
    note: `${point.item_count} 题 · ${point.student_count} 人作答 · 错题率 ${percent(point.wrong_rate, 0)}`,
  })),
);
const typeRows = computed(() =>
  (analytics.value?.question_types || []).map((type) => ({
    key: type.question_type,
    label: QUESTION_TYPES[type.question_type] || type.question_type,
    value: type.score_rate,
    display: percent(type.score_rate, 0),
    note: `${type.item_count} 题 · 完全正确 ${percent(type.correct_rate, 0)}`,
  })),
);

/** 复制班级加入码。 */
async function copy(code) {
  try {
    await navigator.clipboard.writeText(code);
    notify(`已复制加入码 ${code}`);
  } catch {
    notify(`加入码：${code}`);
  }
}

/** 教师只读查看学生的某份练习（先载入试卷再切页，避免闪过出题面板）。 */
async function viewQuiz(id) {
  await openQuiz(id);
  if (s.quiz?.id === id) await navigate("quiz");
}
</script>

<template>
  <!-- 学生：我的班级 -->
  <template v-if="!canManage">
    <div class="page-heading">
      <div>
        <div class="eyebrow">MY CLASSES</div>
        <h2>我的班级</h2>
        <p>输入任课教师提供的班级加入码，练习成绩会计入班级学情。同一门课程只能加入一个班级。</p>
      </div>
    </div>
    <section class="panel join-panel">
      <form class="join-form" @submit.prevent="joinClass">
        <label
          >班级加入码<input v-model="s.joinCode" maxlength="30" placeholder="例如：CSNET2301" autocomplete="off"
        /></label>
        <button class="primary" :disabled="s.joinBusy || !s.joinCode.trim()">
          <LoaderCircle v-if="s.joinBusy" :size="15" class="spin" /><Plus v-else :size="15" /> 加入班级
        </button>
      </form>
    </section>
    <div class="class-cards">
      <article v-for="item in s.myClasses" :key="item.class_id" class="panel class-card" :class="{ current: item.course_id === course?.id }">
        <School :size="22" />
        <div>
          <strong>{{ item.class_name }}</strong>
          <p>{{ item.course_name }}（{{ item.course_code }}）· 任课教师 {{ item.teacher_name }}</p>
          <small>加入码 {{ item.code }} · {{ date(item.joined_at) }} 加入</small>
        </div>
        <button class="text-button" @click="openModal('class-leave', item)">退出班级</button>
      </article>
      <div v-if="!s.myClasses.length" class="empty-state">
        <Users :size="30" />
        <h3>还没有加入班级</h3>
        <p>不加入班级也可以正常问答与刷题，只是成绩不会出现在班级学情中。</p>
      </div>
    </div>
  </template>

  <!-- 教师：班级学情 -->
  <template v-else>
    <div class="page-heading">
      <div>
        <div class="eyebrow">CLASS INSIGHTS</div>
        <h2>班级学情</h2>
        <p>按班级汇总学生的练习成绩与知识点掌握情况，数据随学生交卷实时更新。</p>
      </div>
      <button class="primary" @click="openModal('class-create')"><Plus :size="16" /> 创建班级</button>
    </div>

    <div class="class-tabs" role="tablist" aria-label="选择班级">
      <button
        v-for="item in s.classes"
        :key="item.id"
        role="tab"
        :aria-selected="item.id === s.classId"
        :class="{ active: item.id === s.classId }"
        @click="selectClass(item.id)"
      >
        <strong>{{ item.name }}</strong><small>{{ item.member_count }} 人 · {{ item.quiz_count }} 次练习</small>
      </button>
    </div>
    <div v-if="!s.classes.length" class="empty-state large">
      <School :size="34" />
      <h3>还没有授课班级</h3>
      <p>创建班级后把加入码发给学生，学生注册或进入“我的班级”填写即可加入。</p>
    </div>

    <template v-if="currentClass && analytics">
      <section class="class-code-strip">
        <span>加入码</span><strong class="tabular">{{ currentClass.code }}</strong>
        <button class="icon-button" aria-label="复制加入码" title="复制" @click="copy(currentClass.code)"><Copy :size="14" /></button>
        <span class="divider"></span>
        <button class="text-button danger-text" @click="openModal('class-delete', currentClass)">
          <Trash2 :size="13" /> 删除班级
        </button>
      </section>

      <div class="stat-row">
        <StatTile label="班级学生" :value="analytics.summary.student_count" :note="`${analytics.summary.active_students} 人已练习`" />
        <StatTile
          label="已批改练习"
          :value="analytics.summary.quiz_count"
          :note="analytics.summary.grading_count ? `另有 ${analytics.summary.grading_count} 份批改中` : '已提交并完成批改'"
        />
        <StatTile
          label="平均得分率"
          :value="analytics.summary.average_percent == null ? '—' : `${analytics.summary.average_percent}%`"
          :note="analytics.summary.average_score == null ? '暂无练习' : `平均 ${analytics.summary.average_score} 分 / 份`"
        />
        <StatTile
          label="整体正确率"
          :value="percent(analytics.summary.correct_rate)"
          :note="`${analytics.summary.item_count} 道题中完全正确的比例`"
        />
      </div>

      <div class="insight-grid">
        <section class="panel">
          <div class="section-mini-heading"><h3>知识点得分率</h3><span>由低到高</span></div>
          <RankedBars
            :rows="pointRows"
            :threshold="analytics.weak_threshold"
            :threshold-label="`参考线：得分率 ${Math.round(analytics.weak_threshold * 100)}%，低于此值标记为薄弱`"
            caption="各知识点得分率"
            empty-text="班级学生完成练习后，这里会显示各知识点的得分率。"
          />
        </section>
        <section class="panel">
          <div class="section-mini-heading"><h3>题型表现</h3></div>
          <RankedBars :rows="typeRows" caption="各题型得分率" empty-text="暂无已批改的题目" />
        </section>
      </div>

      <section class="panel student-table">
        <div class="section-mini-heading"><h3>学生学情明细</h3><span>点击学生查看练习记录与错题知识点</span></div>
        <table>
          <thead>
            <tr>
              <th>学生</th>
              <th>练习次数</th>
              <th>最近练习</th>
              <th>平均得分率</th>
              <th>整体正确率</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in analytics.students" :key="row.student_id" :class="{ selected: s.studentDetail?.student.id === row.student_id }">
              <td>
                <button class="file-name" @click="openStudent(row.student_id)">
                  <span class="avatar small-avatar">{{ row.name.slice(0, 1) }}</span
                  ><span><strong>{{ row.name }}</strong><small>{{ row.username }}</small></span>
                </button>
              </td>
              <td class="tabular">{{ row.quiz_count }}</td>
              <td class="muted">{{ row.last_practice ? date(row.last_practice) : "—" }}</td>
              <td class="tabular">{{ row.average_percent == null ? "—" : `${row.average_percent}%` }}</td>
              <td class="tabular">{{ percent(row.correct_rate) }}</td>
              <td>
                <button class="icon-button" aria-label="移出班级" title="移出班级" @click="openModal('member-remove', row)">
                  <UserMinus :size="15" />
                </button>
              </td>
            </tr>
          </tbody>
        </table>
        <p v-if="!analytics.students.length" class="empty-compact">班级还没有学生。把加入码 {{ currentClass.code }} 发给学生即可。</p>
      </section>

      <section v-if="s.studentDetail" class="panel student-detail">
        <div class="section-mini-heading">
          <h3>{{ s.studentDetail.student.name }} 的练习记录</h3>
          <button aria-label="收起" @click="s.studentDetail = null"><X :size="14" /> 收起</button>
        </div>
        <div class="weak-points" v-if="s.studentDetail.weak_points.length">
          <span>错题集中的知识点：</span>
          <span v-for="point in s.studentDetail.weak_points" :key="point.knowledge_point" class="tiny-badge amber"
            >{{ point.knowledge_point }} × {{ point.count }}</span
          >
        </div>
        <div v-for="quiz in s.studentDetail.quizzes" :key="quiz.id" class="quiz-row">
          <button class="quiz-open" @click="viewQuiz(quiz.id)">
            <strong>{{ quiz.topic }}</strong>
            <small>{{ date(quiz.created_at) }} · {{ quiz.question_count }} 题</small>
          </button>
          <span class="status-pill" :class="quiz.status === 'graded' ? 'ready' : 'queued'">{{ STATUSES[quiz.status] }}</span>
          <span v-if="quiz.status === 'graded'" class="quiz-score tabular">{{ score(quiz.total_score) }} / {{ score(quiz.max_score) }}</span>
          <ArrowUpRight :size="14" />
        </div>
        <p v-if="!s.studentDetail.quizzes.length" class="empty-compact">该学生在本课程还没有练习。</p>
      </section>
      <p class="scope-note">{{ analytics.scope }}</p>
    </template>
  </template>
</template>
