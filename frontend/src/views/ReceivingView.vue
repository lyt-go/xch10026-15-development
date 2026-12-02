<template>
  <section class="page receiving-page" data-testid="receiving-view">
    <header class="page-head">
      <div>
        <h2>按箱收料 · 开箱签收</h2>
        <p class="page-desc">
          实验室对装箱清单批量办理开箱签收并生成签收回执，供取样组查收、室内试验按回执实际接收范围领用样品。
          标签与登记不符的样品挂起待核，未核对清楚不得进入试验；同一签收重复送达只保留一个有效回执。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="receiving-refresh" type="button" :disabled="loading" @click="refreshAll">
          {{ loading ? '加载中…' : '刷新收料数据' }}
        </button>
        <RouterLink class="btn primary" to="/lab_test">前往室内试验</RouterLink>
      </div>
    </header>

    <div v-if="banner" class="banner" :class="banner.kind" data-testid="action-banner" role="status">
      <span class="banner-text">{{ banner.text }}</span>
      <button class="banner-close" type="button" aria-label="关闭提示" @click="banner = null">×</button>
    </div>

    <div class="stat-row" v-if="box">
      <article class="stat-card">
        <span class="stat-label">当前箱装箱样品</span>
        <strong class="stat-value">{{ box.counts.lines }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">回执实际接收</span>
        <strong class="stat-value ok-text">{{ box.counts.accepted }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">待核 / 待补签</span>
        <strong class="stat-value warn-text">{{ box.counts.pending }}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">有效签收回执</span>
        <strong class="stat-value">{{ box.counts.valid_receipts }}</strong>
      </article>
    </div>

    <div class="recv-layout">
      <aside class="box-list-panel">
        <h3>收料箱 / 装箱清单</h3>
        <button
          v-for="item in boxes"
          :key="item.箱号"
          type="button"
          class="box-card"
          :class="{ active: item.箱号 === selectedCode }"
          :data-testid="`box-item-${item.箱号}`"
          @click="selectBox(item.箱号)"
        >
          <div class="box-card-head">
            <strong>{{ item.箱号 }}</strong>
            <span class="status-pill" :class="boxStatusClass(item.status)">{{ item.status }}</span>
          </div>
          <div class="box-card-meta">{{ item.装箱单号 }} · {{ item.送样组 }}</div>
          <div class="box-card-count">
            样品 {{ item.counts.lines }} · 已接收 {{ item.counts.accepted }} · 待核 {{ item.counts.pending }}
          </div>
        </button>
        <p v-if="!boxes.length" class="muted">暂无收料箱</p>
      </aside>

      <div v-if="box" class="recv-main">
        <!-- 1. 装箱清单核对 -->
        <section class="panel" data-testid="packing-panel">
          <div class="panel-head">
            <h3>装箱清单 {{ box.箱号 }}</h3>
            <span class="muted">{{ box.装箱单号 }}｜送样：{{ box.送样组 }}｜装箱日期 {{ box.装箱日期 }}</span>
          </div>
          <p class="box-remark">{{ box.备注说明 }}</p>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr>
                  <th>样品编号</th>
                  <th>标签深度</th>
                  <th>采样记录深度</th>
                  <th>标签核对</th>
                  <th>当前状态 / 等待原因</th>
                  <th>补交凭据</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="line in box.lines"
                  :key="line.sample_id"
                  :data-testid="`line-${line.sample_id}`"
                  :class="{ 'row-discrepancy': line.match === false && line.wait_reason?.blocking }"
                >
                  <td><strong>{{ line.sample_id }}</strong></td>
                  <td>{{ line.标签深度 ?? '—' }}</td>
                  <td>{{ line.采样记录深度 ?? '—' }}</td>
                  <td>
                    <span class="check-tag" :class="line.match ? 'ok' : 'bad'">
                      {{ line.match ? '相符' : '不符' }}
                    </span>
                  </td>
                  <td class="reason-cell">
                    <span class="reason-chip" :class="reasonClass(line.wait_reason?.kind)">
                      {{ reasonShort(line.wait_reason) }}
                    </span>
                    <div class="reason-text">{{ line.wait_reason?.text }}</div>
                  </td>
                  <td>
                    <span v-if="!line.supplements?.length" class="muted">—</span>
                    <div
                      v-for="evidence in line.supplements"
                      :key="evidence.supplement_no"
                      class="ev-tag"
                      :title="evidence.conclusion"
                    >
                      {{ evidence.evidence_no }}
                    </div>
                  </td>
                  <td class="row-actions">
                    <button
                      v-if="line.match === false && line.wait_reason?.kind !== 'accepted'"
                      class="link"
                      type="button"
                      :data-testid="`supplement-btn-${line.sample_id}`"
                      @click="focusSupplement(line.sample_id)"
                    >
                      补交凭据
                    </button>
                    <button
                      v-if="line.wait_reason?.code === 'evidence_ready_pending_resign'"
                      class="link strong-link"
                      type="button"
                      :data-testid="`resign-line-btn-${line.sample_id}`"
                      @click="resignLine(line.sample_id)"
                    >
                      办理补签
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- 2. 批量签收 / 重投 / 断连恢复 -->
        <section class="panel" data-testid="signoff-panel">
          <div class="panel-head">
            <h3>批量开箱签收</h3>
            <span class="muted">对装箱清单逐件核对标签与登记后批量签收并生成回执；同一请求号重复送达幂等返回同一回执</span>
          </div>
          <div class="action-bar">
            <label class="field">
              <span>签收请求号（幂等键）</span>
              <input v-model="requestId" data-testid="signoff-request-id" placeholder="如 REQ-C18-001" />
            </label>
            <label class="field narrow">
              <span>实验员</span>
              <input v-model="actor" data-testid="signoff-actor" />
            </label>
            <button
              class="btn primary"
              type="button"
              data-testid="signoff-btn"
              :disabled="busy === 'signoff'"
              @click="submitSignoff"
            >
              {{ busy === 'signoff' ? '签收处理中…' : '批量开箱签收' }}
            </button>
            <button
              class="btn"
              type="button"
              data-testid="redeliver-btn"
              :disabled="busy === 'signoff'"
              @click="submitSignoff"
            >
              原请求重投（断连重试）
            </button>
            <button
              class="btn ghost"
              type="button"
              data-testid="request-lookup-btn"
              :disabled="busy === 'lookup'"
              @click="lookupRequest"
            >
              断连恢复：查请求结果
            </button>
          </div>
          <div v-if="requestLookup" class="lookup-box" data-testid="request-lookup-result">
            <template v-if="requestLookup.found && requestLookup.receipt">
              请求 <code>{{ requestLookup.request_id }}</code> 已生成回执
              <strong>{{ requestLookup.receipt.receipt_no }}</strong>，实际接收范围：
              <span class="chip ok">{{ requestLookup.receipt.accepted_sample_ids.join('、') || '无' }}</span>
              <span v-if="requestLookup.receipt.pending_sample_ids.length" class="chip warn">
                待核 {{ requestLookup.receipt.pending_sample_ids.join('、') }}
              </span>
            </template>
            <template v-else>
              请求 <code>{{ requestLookup.request_id }}</code> 尚无回执记录，可能未送达，请用同一请求号重投。
            </template>
          </div>
        </section>

        <!-- 3. 签收回执 -->
        <section v-if="latestReceipt" class="panel receipt-panel" data-testid="receipt-panel">
          <div class="panel-head">
            <h3>签收回执 {{ latestReceipt.receipt_no }}</h3>
            <span class="status-pill" :class="receiptStatusClass(latestReceipt.status)">{{ latestReceipt.status }}</span>
          </div>
          <div class="receipt-meta">
            <span>签收请求：<code>{{ latestReceipt.request_id }}</code></span>
            <span>签收人：{{ latestReceipt.actor }}</span>
            <span>生成时间：{{ latestReceipt.created_at }}</span>
            <span>累计送达：{{ latestReceipt.deliveries }} 次</span>
          </div>

          <div class="scope-row">
            <div class="scope-block">
              <span class="scope-label">回执实际接收范围（供室内试验领用）</span>
              <div class="chip-row">
                <span
                  v-for="sid in latestReceipt.accepted_sample_ids"
                  :key="sid"
                  class="chip ok"
                  :data-testid="`accepted-chip-${sid}`"
                >{{ sid }}</span>
                <span v-if="!latestReceipt.accepted_sample_ids.length" class="muted">无</span>
              </div>
            </div>
            <div class="scope-block">
              <span class="scope-label">待核范围（未核对清楚，不得进入试验）</span>
              <div class="chip-row">
                <span
                  v-for="sid in latestReceipt.pending_sample_ids"
                  :key="sid"
                  class="chip warn"
                  :data-testid="`pending-chip-${sid}`"
                >{{ sid }}</span>
                <span v-if="!latestReceipt.pending_sample_ids.length" class="chip ok">全部核对清楚</span>
              </div>
            </div>
          </div>

          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr>
                  <th>样品</th>
                  <th>签收决定</th>
                  <th>差异留痕（标签 / 登记）</th>
                  <th>等待原因说明</th>
                  <th>关联试验</th>
                  <th>领用</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="item in latestReceipt.items"
                  :key="item.sample_id"
                  :data-testid="`receipt-item-${item.sample_id}`"
                >
                  <td><strong>{{ item.sample_id }}</strong></td>
                  <td>
                    <span class="decision-tag" :class="item.decision">
                      {{ item.decision === 'accepted' ? '已接收' : '待核' }}
                    </span>
                    <div v-if="item.accepted_via === 'supplement_resign'" class="sub-note">经补交凭据补签接收</div>
                  </td>
                  <td>
                    <template v-if="item.discrepancy">
                      <div class="disc-pair"><span class="disc-label">标签</span><b class="disc-bad">{{ item.discrepancy.label_depth }}</b></div>
                      <div class="disc-pair"><span class="disc-label">登记</span><b>{{ item.discrepancy.record_depth }}</b></div>
                    </template>
                    <span v-else class="muted">一致</span>
                  </td>
                  <td class="reason-cell">
                    <span class="reason-chip" :class="reasonClass(item.wait_reason?.kind)">
                      {{ reasonShort(item.wait_reason) }}
                    </span>
                    <div class="reason-text">{{ item.wait_reason?.text }}</div>
                  </td>
                  <td>
                    <div v-for="test in item.lab_tests" :key="test.id" class="test-line">
                      <span class="test-brief">{{ test.试验编号 }}（{{ test.status }}）</span>
                      <button
                        class="link"
                        type="button"
                        :data-testid="`start-test-receipt-${item.sample_id}`"
                        :disabled="busy === `test-${item.sample_id}`"
                        @click="startTest(item.sample_id)"
                      >申请开始试验</button>
                    </div>
                    <span v-if="!item.lab_tests?.length" class="muted">无试验记录</span>
                  </td>
                  <td>
                    <span v-if="item.claimed" class="chip ok">已领用</span>
                    <button
                      v-else-if="item.decision === 'accepted'"
                      class="link"
                      type="button"
                      :data-testid="`claim-one-${item.sample_id}`"
                      @click="claimOne(item.sample_id)"
                    >领用样品</button>
                    <button
                      v-else
                      class="link danger-link"
                      type="button"
                      :data-testid="`claim-blocked-${item.sample_id}`"
                      @click="claimOne(item.sample_id)"
                    >尝试领用（应被拒）</button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>

          <div class="action-bar">
            <button
              class="btn primary"
              type="button"
              data-testid="claim-btn"
              :disabled="busy === 'claim'"
              @click="claimAll"
            >
              按回执实际范围领用全部已接收样品
            </button>
            <span class="muted small">领用只认回执当前接收范围：C18 即使 S1、S2 两件合格，也不会把待补签的 S3 计入。</span>
          </div>

          <div v-if="latestReceipt.amendments.length" class="sub-section">
            <h4>原箱补签记录</h4>
            <div
              v-for="amendment in latestReceipt.amendments"
              :key="amendment.amendment_no"
              class="record-card amend-card"
              :data-testid="`amendment-${amendment.amendment_no}`"
            >
              <div><strong>{{ amendment.amendment_no }}</strong>｜请求 {{ amendment.request_id }}｜{{ amendment.actor }}｜{{ amendment.at }}</div>
              <div>补签样品：{{ amendment.sample_ids.join('、') }}；依据凭据：{{ amendment.evidence_refs.join('、') || '—' }}；补签后范围：{{ amendment.scope_after.join('、') }}</div>
            </div>
          </div>

          <div v-if="latestReceipt.claims.length" class="sub-section">
            <h4>领用记录</h4>
            <div v-for="claim in latestReceipt.claims" :key="claim.claim_no" class="record-card claim-card">
              <strong>{{ claim.claim_no }}</strong>：{{ claim.sample_ids.join('、') }}（{{ claim.actor }}，{{ claim.at }}）
            </div>
          </div>

          <div v-if="latestReceipt.conflicts.length" class="sub-section conflict-section">
            <h4>重投 / 补交冲突处置留痕</h4>
            <div
              v-for="(conflict, index) in latestReceipt.conflicts"
              :key="`${conflict.request_id}-${index}`"
              class="record-card conflict-card"
              data-testid="conflict-record"
            >
              <div><strong>{{ conflict.kind }}</strong>｜请求 {{ conflict.request_id }}｜{{ conflict.at }}</div>
              <div>关联补交凭据：{{ conflict.supplement_nos.join('、') }}</div>
              <div class="resolution">{{ conflict.resolution }}</div>
            </div>
          </div>
        </section>

        <!-- 4. 补交凭据 -->
        <section ref="supplementPanel" class="panel supplement-panel" data-testid="supplement-panel">
          <div class="panel-head">
            <h3>标签差异补交凭据（取样组）</h3>
            <span class="muted">S3 最初 8 米 / 登记 6 米的差异永久留痕，S3 补签时必须仍能查到差异与本凭据</span>
          </div>
          <div class="disc-callout" data-testid="s3-discrepancy-callout">
            <span class="disc-title">C18 · S3 差异</span>
            <span>标签写 <b class="disc-bad">8米</b></span>
            <span class="neq">≠</span>
            <span>采样记录 <b>6米</b></span>
            <span class="muted">未核对清楚的样品不能进入试验</span>
          </div>
          <form class="supp-form" @submit.prevent="submitSupplement">
            <label class="field">
              <span>样品编号</span>
              <select v-model="supp.sample_id" data-testid="supplement-sample">
                <option
                  v-for="line in box.lines"
                  :key="line.sample_id"
                  :value="line.sample_id"
                >{{ line.sample_id }}（标签 {{ line.标签深度 }}／登记 {{ line.采样记录深度 }}）</option>
              </select>
            </label>
            <label class="field">
              <span>凭据编号</span>
              <input v-model="supp.evidence_no" data-testid="supplement-evidence-no" required />
            </label>
            <label class="field">
              <span>凭据类型</span>
              <input v-model="supp.evidence_kind" />
            </label>
            <label class="field">
              <span>确认深度</span>
              <input v-model="supp.confirmed_depth" placeholder="如 6米" />
            </label>
            <label class="field grow">
              <span>确认结论</span>
              <input v-model="supp.conclusion" data-testid="supplement-conclusion" />
            </label>
            <label class="field narrow">
              <span>提交人</span>
              <input v-model="supp.actor" />
            </label>
            <label class="field grow">
              <span>备注</span>
              <input v-model="supp.note" />
            </label>
            <div class="form-actions">
              <button class="btn accent" type="submit" data-testid="supplement-submit" :disabled="busy === 'supplement'">
                {{ busy === 'supplement' ? '提交中…' : '提交补交凭据' }}
              </button>
            </div>
          </form>
          <div v-if="box.supplements.length" class="sub-section">
            <h4>已登记补交凭据</h4>
            <div
              v-for="evidence in box.supplements"
              :key="evidence.supplement_no"
              class="record-card ev-card"
              data-testid="supplement-record"
            >
              <div>
                <strong>{{ evidence.evidence_no }}</strong>（内部号 {{ evidence.supplement_no }}）｜
                {{ evidence.sample_id }}｜{{ evidence.evidence_kind }}｜{{ evidence.actor }}｜{{ evidence.at }}
              </div>
              <div>确认深度：{{ evidence.confirmed_depth || '—' }}；结论：{{ evidence.conclusion || '—' }}</div>
              <div class="snapshot">
                差异快照：标签 {{ evidence.discrepancy_snapshot?.label_depth }}／登记
                {{ evidence.discrepancy_snapshot?.record_depth }}
              </div>
            </div>
          </div>
        </section>

        <!-- 5. 原箱补签 -->
        <section class="panel resign-panel" data-testid="resign-panel">
          <div class="panel-head">
            <h3>回到原箱办理补签（实验员）</h3>
            <span class="muted">补交凭据到达后从 C18 原箱继续；已受理的 S1/S2 不再办签收</span>
          </div>
          <div class="action-bar">
            <label class="field">
              <span>补签请求号（幂等键）</span>
              <input v-model="resignRequestId" data-testid="resign-request-id" />
            </label>
            <button
              class="btn primary"
              type="button"
              data-testid="resign-s3-btn"
              :disabled="busy === 'resign'"
              @click="resignS3"
            >
              {{ busy === 'resign' ? '补签处理中…' : `对 ${supp.sample_id} 凭补交凭据补签` }}
            </button>
          </div>
        </section>

        <!-- 6. 室内试验资格 -->
        <section class="panel" data-testid="tests-panel">
          <div class="panel-head">
            <h3>室内试验申请（实际接收的试验资格）</h3>
            <span class="muted">开始试验前由收料回执范围闸门校验；补签前后分别尝试，资格随回执范围变化</span>
          </div>
          <div class="table-scroll">
            <table class="data-table">
              <thead>
                <tr><th>试验编号</th><th>样品</th><th>试验项目</th><th>试验状态</th><th>收料资格</th><th>操作</th></tr>
              </thead>
              <tbody>
                <tr v-for="test in c18Tests" :key="String(test.id)" :data-testid="`test-row-${test['样品编号']}`">
                  <td>{{ test['试验编号'] }}</td>
                  <td><strong>{{ test['样品编号'] }}</strong></td>
                  <td>{{ test['试验项目'] }}</td>
                  <td><span class="status-pill" :class="testStatusClass(String(test.status))">{{ test.status }}</span></td>
                  <td>
                    <span v-if="gateFor(String(test['样品编号']))?.kind === 'accepted'" class="chip ok">可试验（回执已接收）</span>
                    <span v-else class="chip warn">
                      {{ gateFor(String(test['样品编号']))?.kind === 'own_label' ? '不可试验：本件标签差异待核/待补签' : '不可试验：随箱等待签收' }}
                    </span>
                  </td>
                  <td class="row-actions">
                    <button
                      class="link"
                      type="button"
                      :data-testid="`start-test-row-${test['样品编号']}`"
                      :disabled="busy === `test-${test['样品编号']}`"
                      @click="startTest(String(test['样品编号']))"
                    >申请开始试验</button>
                  </td>
                </tr>
                <tr v-if="!c18Tests.length">
                  <td colspan="6" class="empty-state">C18 箱内样品暂无试验记录</td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <!-- 7. 审计时间线 -->
        <section class="panel" data-testid="audit-panel">
          <div class="panel-head">
            <h3>收料操作与冲突时间线</h3>
            <button class="btn ghost" type="button" data-testid="audit-refresh" @click="loadBox">刷新时间线</button>
          </div>
          <ol class="timeline-list">
            <li
              v-for="event in [...box.events].reverse()"
              :key="event.id"
              class="timeline-item"
              :data-testid="`event-${event.type}`"
            >
              <span class="event-dot" :class="evTypeClass(event.type)"></span>
              <div class="event-body">
                <div class="event-head">
                  <span class="event-type" :class="evTypeClass(event.type)">{{ eventTypeLabel(event.type) }}</span>
                  <span class="event-time">{{ event.at }}</span>
                  <span class="event-actor">{{ event.actor }}</span>
                </div>
                <div class="event-detail">{{ event.detail }}</div>
              </div>
            </li>
            <li v-if="!box.events.length" class="muted">尚无操作记录</li>
          </ol>
        </section>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { listEntries } from '@/api/backend-service'
import {
  receivingApi,
  type BoxDetail,
  type Receipt,
  type WaitReason,
} from '@/api/receiving'
import type { EntryRow } from '@/data/types'

type BannerKind = 'ok' | 'error' | 'info'
interface Banner {
  kind: BannerKind
  text: string
}

const boxes = ref<BoxDetail[]>([])
const box = ref<BoxDetail | null>(null)
const labTests = ref<EntryRow[]>([])
const selectedCode = ref('C18')
const loading = ref(false)
const busy = ref('')
const banner = ref<Banner | null>(null)
const supplementPanel = ref<HTMLElement | null>(null)
const requestLookup = ref<Awaited<ReturnType<typeof receivingApi.getRequestResult>> | null>(null)

const requestId = ref('REQ-C18-001')
const actor = ref('实验员')
const resignRequestId = ref('AMD-REQ-C18-S3-001')
const supp = ref({
  sample_id: 'S3',
  evidence_no: 'EV-20261202-S3-01',
  evidence_kind: '标签确认凭据',
  confirmed_depth: '6米',
  conclusion: '标签 8米 系书写错误，以采样记录 6米 为准',
  actor: '取样员',
  note: '取样组补交的标签确认单，与现场采样记录核对一致',
})

const latestReceipt = computed<Receipt | null>(() => box.value?.latest_receipt ?? null)

const c18Tests = computed<EntryRow[]>(() => {
  const sampleIds = new Set((box.value?.lines ?? []).map((line) => line.sample_id))
  return labTests.value.filter((row) => sampleIds.has(String(row['样品编号'])))
})

function flash(kind: BannerKind, text: string) {
  banner.value = { kind, text }
}

async function refreshAll() {
  loading.value = true
  try {
    const [boxesResp, testsResp] = await Promise.all([
      receivingApi.listBoxes(),
      listEntries('lab_test'),
    ])
    boxes.value = boxesResp.items
    labTests.value = testsResp.items
    if (!boxes.value.some((item) => item.箱号 === selectedCode.value) && boxes.value.length) {
      selectedCode.value = boxes.value[0].箱号
    }
    await loadBox()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '收料数据加载失败')
  } finally {
    loading.value = false
  }
}

async function loadBox() {
  const response = await receivingApi.getBox(selectedCode.value)
  box.value = response.box
}

async function selectBox(code: string) {
  selectedCode.value = code
  requestLookup.value = null
  try {
    await loadBox()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '箱详情加载失败')
  }
}

async function submitSignoff() {
  busy.value = 'signoff'
  try {
    const result = await receivingApi.signoff(selectedCode.value, {
      request_id: requestId.value.trim(),
      actor: actor.value,
    })
    flash(result.ok ? 'ok' : 'error', result.message || '签收请求已处理')
    requestLookup.value = null
    await refreshAll()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '签收请求失败')
  } finally {
    busy.value = ''
  }
}

async function lookupRequest() {
  busy.value = 'lookup'
  try {
    requestLookup.value = await receivingApi.getRequestResult(requestId.value.trim())
    flash('info', requestLookup.value.found
      ? `请求 ${requestLookup.value.request_id} 已查到回执结果`
      : `请求 ${requestLookup.value.request_id} 尚未查到回执`)
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '请求结果查询失败')
  } finally {
    busy.value = ''
  }
}

function focusSupplement(sampleId: string) {
  supp.value.sample_id = sampleId
  if (sampleId === 'S3' && !supp.value.evidence_no) {
    supp.value.evidence_no = `EV-${selectedCode.value}-${sampleId}-01`
  }
  supplementPanel.value?.scrollIntoView({ behavior: 'smooth', block: 'center' })
}

async function submitSupplement() {
  if (!supp.value.evidence_no.trim()) {
    flash('error', '请填写补交凭据编号')
    return
  }
  busy.value = 'supplement'
  try {
    const result = await receivingApi.submitSupplement(selectedCode.value, { ...supp.value })
    flash(result.ok ? 'ok' : 'error', result.message || '补交凭据已登记')
    await refreshAll()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '补交凭据提交失败')
  } finally {
    busy.value = ''
  }
}

async function submitResign(sampleIds: string[], idempotencyKey: string) {
  busy.value = 'resign'
  try {
    const result = await receivingApi.resign(selectedCode.value, {
      sample_ids: sampleIds,
      request_id: idempotencyKey,
      actor: actor.value,
    })
    flash(result.ok ? 'ok' : 'error', result.message || '补签已处理')
    await refreshAll()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '补签失败')
  } finally {
    busy.value = ''
  }
}

function resignS3() {
  void submitResign([supp.value.sample_id], resignRequestId.value.trim() || `AMD-REQ-${selectedCode.value}-S3-001`)
}

function resignLine(sampleId: string) {
  supp.value.sample_id = sampleId
  void submitResign([sampleId], `AMD-REQ-${selectedCode.value}-${sampleId}-001`)
}

async function claimAll() {
  const receiptNo = latestReceipt.value?.receipt_no
  if (!receiptNo) {
    flash('error', '尚无签收回执，无法领用')
    return
  }
  busy.value = 'claim'
  try {
    const result = await receivingApi.claim(receiptNo, { actor: actor.value })
    flash(result.ok ? 'ok' : 'error', result.message || '领用已办理')
    await refreshAll()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '领用失败')
  } finally {
    busy.value = ''
  }
}

async function claimOne(sampleId: string) {
  const receiptNo = latestReceipt.value?.receipt_no
  if (!receiptNo) {
    flash('error', '尚无签收回执，无法领用')
    return
  }
  busy.value = 'claim'
  try {
    const result = await receivingApi.claim(receiptNo, { sample_ids: [sampleId], actor: actor.value })
    flash(result.ok ? 'ok' : 'error', result.message || `样品 ${sampleId} 领用已办理`)
    await refreshAll()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '领用失败')
  } finally {
    busy.value = ''
  }
}

async function startTest(sampleId: string) {
  busy.value = `test-${sampleId}`
  try {
    const result = await receivingApi.startTest({ sample_id: sampleId })
    flash(result.ok ? 'ok' : 'error', result.message || `样品 ${sampleId} 试验申请已处理`)
    await refreshAll()
  } catch (error) {
    flash('error', error instanceof Error ? error.message : '试验申请失败')
  } finally {
    busy.value = ''
  }
}

function gateFor(sampleId: string): WaitReason | null {
  return box.value?.lines.find((line) => line.sample_id === sampleId)?.wait_reason ?? null
}

function reasonShort(reason?: WaitReason | null): string {
  if (!reason) return '未核对'
  switch (reason.code) {
    case 'accepted':
      return '已接收'
    case 'own_label_mismatch':
    case 'own_label_mismatch_pending_signoff':
      return '本件标签不符'
    case 'evidence_ready_pending_resign':
      return '凭据已交·待补签'
    case 'cohort_box_pending':
    case 'awaiting_box_signoff':
      return '随箱等待'
    default:
      return reason.kind === 'accepted' ? '已接收' : '待核'
  }
}

function reasonClass(kind?: string): string {
  if (kind === 'accepted') return 'reason-accepted'
  if (kind === 'own_label') return 'reason-own'
  if (kind === 'box_cohort') return 'reason-cohort'
  return 'reason-unknown'
}

function boxStatusClass(status: string): string {
  if (status === '已签收') return 'pill-done'
  if (status === '部分接收') return 'pill-warn'
  return 'pill-pending'
}

function receiptStatusClass(status: string): string {
  return boxStatusClass(status)
}

function testStatusClass(status: string): string {
  if (status === '已报告') return 'pill-done'
  if (status === '试验中') return 'pill-running'
  if (status === '需重做') return 'pill-bad'
  return 'pill-pending'
}

function eventTypeLabel(type: string): string {
  const map: Record<string, string> = {
    signoff_created: '批量签收',
    signoff_redelivered: '签收重投',
    signoff_redelivery_conflict_resolved: '重投冲突处置',
    supplement_submitted: '补交凭据',
    resign_completed: '原箱补签',
    resign_redelivered: '补签重投',
    samples_claimed: '回执领用',
  }
  return map[type] ?? type
}

function evTypeClass(type: string): string {
  if (type.includes('conflict')) return 'ev-conflict'
  if (type.includes('resign')) return 'ev-resign'
  if (type.includes('supplement')) return 'ev-supplement'
  if (type.includes('claim')) return 'ev-claim'
  if (type.includes('redeliver')) return 'ev-replay'
  return 'ev-signoff'
}

onMounted(() => {
  void refreshAll()
})
</script>

<style scoped>
.receiving-page {
  --recv-ok: #15803d;
  --recv-warn: #b45309;
  --recv-bad: #b91c1c;
  --recv-brand: #175849;
}

.banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  margin: 12px 0;
  padding: 10px 14px;
  border-radius: 10px;
  border: 1px solid var(--border);
  font-size: 13px;
  line-height: 1.6;
}
.banner.ok { background: #ecfdf3; border-color: #a7f3d0; color: #166534; }
.banner.error { background: #fef2f2; border-color: #fecaca; color: #991b1b; }
.banner.info { background: #eff6ff; border-color: #bfdbfe; color: #1e40af; }
.banner-text { flex: 1; white-space: pre-wrap; }
.banner-close {
  border: none;
  background: transparent;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  color: inherit;
  opacity: 0.6;
}

.ok-text { color: var(--recv-ok); }
.warn-text { color: var(--recv-warn); }
.muted { color: var(--muted); font-size: 12px; }
.small { font-size: 12px; }

.recv-layout {
  display: grid;
  grid-template-columns: 240px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}
.box-list-panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 12px;
  position: sticky;
  top: 16px;
}
.box-list-panel h3 { margin: 0 0 10px; font-size: 14px; color: #344e40; }
.box-card {
  display: block;
  width: 100%;
  text-align: left;
  border: 1px solid var(--border);
  background: #fafcfb;
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 8px;
  cursor: pointer;
  font: inherit;
  transition: border-color 0.15s, box-shadow 0.15s, background 0.15s;
}
.box-card:hover { border-color: #708c70; }
.box-card.active {
  border-color: var(--recv-brand);
  background: #eef4ec;
  box-shadow: 0 0 0 2px rgb(23 88 73 / 12%);
}
.box-card-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.box-card-head strong { font-size: 15px; }
.box-card-meta { font-size: 12px; color: var(--muted); margin: 4px 0; }
.box-card-count { font-size: 12px; color: #344e40; }

.recv-main { min-width: 0; display: flex; flex-direction: column; gap: 14px; }
.panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 16px;
}
.panel-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
}
.panel-head h3 { margin: 0; font-size: 16px; color: #192e27; }
.box-remark {
  margin: 0 0 12px;
  padding: 8px 12px;
  background: #f6f8f5;
  border-left: 3px solid #708c70;
  border-radius: 4px;
  font-size: 12.5px;
  color: #41564c;
  line-height: 1.7;
}

.status-pill, .check-tag, .chip, .reason-chip, .decision-tag {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  white-space: nowrap;
}
.pill-pending { background: #fef3c7; color: #92400e; }
.pill-warn { background: #ffedd5; color: #9a3412; }
.pill-done { background: #dcfce7; color: #166534; }
.pill-running { background: #dbeafe; color: #1e40af; }
.pill-bad { background: #fee2e2; color: #991b1b; }

.check-tag.ok { background: #dcfce7; color: #166534; }
.check-tag.bad { background: #fee2e2; color: #991b1b; }

.chip.ok { background: #dcfce7; color: #166534; }
.chip.warn { background: #fef3c7; color: #92400e; }
.chip-row { display: flex; flex-wrap: wrap; gap: 6px; }

.reason-cell { min-width: 220px; }
.reason-chip.reason-accepted { background: #dcfce7; color: #166534; }
.reason-chip.reason-own { background: #fee2e2; color: #991b1b; }
.reason-chip.reason-cohort { background: #e0e7ff; color: #3730a3; }
.reason-chip.reason-unknown { background: #e5e7eb; color: #374151; }
.reason-text { font-size: 12px; color: #50665e; margin-top: 4px; line-height: 1.55; white-space: normal; }
.row-discrepancy { background: #fffafa; }

.ev-tag {
  display: inline-block;
  margin: 2px 4px 2px 0;
  padding: 1px 8px;
  background: #ecfdf5;
  border: 1px solid #a7f3d0;
  color: #065f46;
  border-radius: 6px;
  font-size: 11.5px;
}

.strong-link { font-weight: 700; }
.danger-link { color: #b91c1c; }
.sub-note { font-size: 11px; color: #15803d; margin-top: 3px; }

.action-bar {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
}
.field { display: flex; flex-direction: column; gap: 4px; font-size: 12px; color: var(--muted); }
.field input, .field select {
  font: inherit;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px 10px;
  min-width: 180px;
  background: #fff;
  color: #192e27;
}
.field.narrow input { min-width: 110px; }
.field.grow { flex: 1; min-width: 200px; }
.field.grow input { width: 100%; }
.form-actions { display: flex; align-items: flex-end; }

.lookup-box {
  margin-top: 12px;
  padding: 10px 12px;
  background: #f8fafc;
  border: 1px dashed #94a3b8;
  border-radius: 8px;
  font-size: 13px;
  line-height: 1.8;
}
.lookup-box code, .receipt-meta code {
  background: #eef2f0;
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 12px;
}

.receipt-panel { border-top: 3px solid var(--recv-brand); }
.receipt-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  font-size: 12.5px;
  color: #41564c;
  margin-bottom: 12px;
}
.scope-row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  margin-bottom: 12px;
}
.scope-block {
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 10px 12px;
  background: #fbfdfb;
}
.scope-label { display: block; font-size: 12px; color: var(--muted); margin-bottom: 6px; }

.disc-pair { display: flex; align-items: center; gap: 6px; font-size: 12.5px; line-height: 1.7; }
.disc-label {
  display: inline-block;
  min-width: 34px;
  text-align: center;
  background: #eef2f0;
  border-radius: 4px;
  font-size: 11px;
  color: #50665e;
  padding: 0 4px;
}
.disc-bad { color: #b91c1c; }
.disc-callout {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
  padding: 12px 14px;
  margin-bottom: 14px;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 10px;
  font-size: 14px;
}
.disc-title { font-weight: 700; color: #991b1b; }
.neq { font-size: 18px; font-weight: 700; color: #b91c1c; }

.supp-form {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
}

.sub-section { margin-top: 14px; }
.sub-section h4 { margin: 0 0 8px; font-size: 13.5px; color: #344e40; }
.record-card {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 9px 12px;
  margin-bottom: 8px;
  font-size: 12.5px;
  line-height: 1.7;
  background: #fcfdfc;
}
.amend-card { border-left: 3px solid #175849; }
.claim-card { border-left: 3px solid #1f6feb; }
.ev-card { border-left: 3px solid #059669; }
.conflict-section .conflict-card {
  border-left: 3px solid #b45309;
  background: #fffbeb;
}
.resolution, .snapshot { color: #50665e; }

.test-line { display: flex; flex-direction: column; gap: 2px; margin-bottom: 4px; }
.test-brief { font-size: 12px; color: #374151; white-space: nowrap; }

.timeline-list { list-style: none; margin: 0; padding: 0; }
.timeline-item { display: flex; gap: 12px; padding: 8px 0; border-bottom: 1px solid #f0f2f5; }
.timeline-item:last-child { border-bottom: none; }
.event-dot {
  flex: 0 0 12px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  margin-top: 5px;
  background: #94a3b8;
}
.event-dot.ev-signoff { background: #175849; }
.event-dot.ev-replay { background: #64748b; }
.event-dot.ev-conflict { background: #d97706; }
.event-dot.ev-supplement { background: #059669; }
.event-dot.ev-resign { background: #1d4ed8; }
.event-dot.ev-claim { background: #1f6feb; }
.event-body { min-width: 0; flex: 1; }
.event-head { display: flex; flex-wrap: wrap; gap: 10px; align-items: baseline; }
.event-type {
  font-size: 12px;
  font-weight: 700;
  padding: 1px 8px;
  border-radius: 999px;
  background: #e6ede7;
  color: #344e40;
}
.event-type.ev-conflict { background: #fef3c7; color: #92400e; }
.event-type.ev-supplement { background: #d1fae5; color: #065f46; }
.event-type.ev-resign { background: #dbeafe; color: #1e40af; }
.event-type.ev-claim { background: #dbeafe; color: #1e40af; }
.event-time { font-size: 11.5px; color: var(--muted); font-family: monospace; }
.event-actor { font-size: 12px; color: #50665e; }
.event-detail { font-size: 12.5px; color: #374151; line-height: 1.7; margin-top: 2px; }

@media (max-width: 1080px) {
  .recv-layout { grid-template-columns: 1fr; }
  .box-list-panel { position: static; }
  .scope-row { grid-template-columns: 1fr; }
}
@media (max-width: 720px) {
  .field input, .field select { min-width: 0; width: 100%; }
  .field, .field.grow, .field.narrow { flex: 1 1 100%; }
}
</style>
