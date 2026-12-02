/** 按箱收料专用接口封装：装箱清单、批量签收、回执、补交、补签、领用与试验资格。 */
import { request } from './client'

export type WaitReasonKind = 'accepted' | 'own_label' | 'box_cohort' | string

export interface WaitReason {
  code: string
  kind: WaitReasonKind
  blocking: boolean
  text: string
}

export interface Discrepancy {
  label_depth?: string
  record_depth?: string
  label_depth_m?: number | null
  record_depth_m?: number | null
  delta_m?: number | null
}

export interface EvidenceRef {
  supplement_no?: string
  evidence_no?: string
  evidence_kind?: string
  sample_id?: string
  confirmed_depth?: string | null
  conclusion?: string
  actor?: string
  at?: string
  discrepancy_snapshot?: Discrepancy
}

export interface DecisionHistoryEntry {
  decision: string
  at: string
  via: string
  request_id?: string
}

export interface ReceiptItem {
  sample_id: string
  标签深度?: string
  label_depth_m?: number | null
  采样记录深度?: string
  record_depth_m?: number | null
  match?: boolean
  decision: 'accepted' | 'pending' | string
  reason_code?: string | null
  reason_text?: string | null
  discrepancy?: Discrepancy | null
  evidence?: EvidenceRef[]
  decision_history?: DecisionHistoryEntry[]
  wait_reason?: WaitReason
  lab_tests?: LabTestBrief[]
  claimed?: boolean
  claimed_at?: string
  accepted_via?: string
  resigned_at?: string
}

export interface Amendment {
  amendment_no: string
  request_id: string
  sample_ids: string[]
  applied_sample_ids?: string[]
  actor: string
  at: string
  remark?: string
  evidence_refs: string[]
  scope_after: string[]
}

export interface ClaimRecord {
  claim_no: string
  sample_ids: string[]
  actor: string
  at: string
  remark?: string
}

export interface ConflictRecord {
  at: string
  kind: string
  request_id: string
  supplement_nos: string[]
  resolution: string
}

export interface ScopeHistoryEntry {
  at: string
  action: string
  request_id?: string
  amendment_no?: string
  accepted: string[]
  pending: string[]
}

export interface Receipt {
  id: number
  receipt_no: string
  request_id: string
  kind: string
  status: string
  actor: string
  created_at: string
  remark?: string
  deliveries: number
  items: ReceiptItem[]
  accepted_sample_ids: string[]
  initial_accepted_sample_ids?: string[]
  pending_sample_ids: string[]
  amendments: Amendment[]
  claims: ClaimRecord[]
  conflicts: ConflictRecord[]
  scope_history: ScopeHistoryEntry[]
  wait_summary?: Record<string, number>
  accepted_scope_text?: string
  pending_scope_text?: string
}

export interface ReceivingLine {
  sample_id: string
  标签深度?: string
  label_depth_m?: number | null
  采样记录深度?: string
  record_depth_m?: number | null
  match?: boolean
  line_state?: string
  supplement_nos?: string[]
  wait_reason?: WaitReason
  supplements?: EvidenceRef[]
}

export interface ReceivingEvent {
  id: number
  at: string
  type: string
  actor: string
  detail: string
  [key: string]: unknown
}

export interface SupplementRecord extends EvidenceRef {
  id: number
  supplement_no: string
  evidence_no: string
  evidence_kind: string
  confirmed_depth?: string | null
  conclusion?: string
  note?: string
}

export interface BoxCounts {
  lines: number
  accepted: number
  pending: number
  supplements: number
  receipts: number
  valid_receipts: number
  conflicts: number
}

export interface BoxDetail {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  箱号: string
  装箱单号?: string
  送样组?: string
  装箱日期?: string
  装箱人?: string
  收料实验室?: string
  备注说明?: string
  current_receipt_no?: string | null
  lines: ReceivingLine[]
  supplements: SupplementRecord[]
  events: ReceivingEvent[]
  receipts: Receipt[]
  latest_receipt?: Receipt | null
  conflicts?: ConflictRecord[]
  counts: BoxCounts
}

export interface LabTestBrief {
  id: number
  试验编号?: string
  试验项目?: string
  status?: string
}

export interface SampleState {
  ok: boolean
  sample_id: string
  in_box: boolean
  box_code?: string
  line?: ReceivingLine | null
  receipt_no?: string | null
  item?: ReceiptItem | null
  wait_reason?: WaitReason | null
  supplements: EvidenceRef[]
  lab_tests: LabTestBrief[]
  test_gate: { allowed: boolean; reason: string | null }
}

export interface Envelope {
  ok: boolean
  message?: string
  code?: string
  [key: string]: unknown
}

export interface SignoffResult extends Envelope {
  replayed?: boolean
  receipt?: Receipt
  box?: BoxDetail
}

export interface SupplementResult extends Envelope {
  supplement?: SupplementRecord
  box?: BoxDetail
}

export interface ResignResult extends Envelope {
  replayed?: boolean
  amendment?: Amendment
  receipt?: Receipt
  box?: BoxDetail
}

export interface ClaimResult extends Envelope {
  claim?: ClaimRecord
  accepted_scope?: string[]
  requested?: string[]
  receipt?: Receipt
  box?: BoxDetail
  eligibility?: SampleState[]
}

export interface StartTestResult extends Envelope {
  test?: Record<string, unknown> | null
  wait_reason?: WaitReason | null
  test_gate?: { allowed: boolean; reason: string | null }
  sample?: SampleState
}

async function getJson<T>(path: string): Promise<T> {
  const response = await request(path)
  return (await response.json()) as T
}

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  return (await response.json()) as T
}

export const receivingApi = {
  listBoxes: () => getJson<{ ok: boolean; items: BoxDetail[]; total: number }>('/api/receiving/boxes'),
  getBox: (boxCode: string) =>
    getJson<{ ok: boolean; box: BoxDetail }>(`/api/receiving/boxes/${encodeURIComponent(boxCode)}`),
  signoff: (
    boxCode: string,
    body: { request_id?: string; actor?: string; remark?: string },
  ) => postJson<SignoffResult>(`/api/receiving/boxes/${encodeURIComponent(boxCode)}/signoff`, body),
  getRequestResult: (requestId: string) =>
    getJson<{ ok: boolean; found: boolean; request_id: string; box_code?: string; receipt?: Receipt }>(
      `/api/receiving/requests/${encodeURIComponent(requestId)}`,
    ),
  listReceipts: (boxCode?: string) =>
    getJson<{ ok: boolean; items: Receipt[]; total: number }>(
      `/api/receiving/receipts${boxCode ? `?box_code=${encodeURIComponent(boxCode)}` : ''}`,
    ),
  getReceipt: (receiptNo: string) =>
    getJson<{ ok: boolean; receipt: Receipt }>(`/api/receiving/receipts/${encodeURIComponent(receiptNo)}`),
  submitSupplement: (
    boxCode: string,
    body: {
      sample_id: string
      evidence_no: string
      evidence_kind?: string
      confirmed_depth?: string
      conclusion?: string
      actor?: string
      note?: string
    },
  ) => postJson<SupplementResult>(`/api/receiving/boxes/${encodeURIComponent(boxCode)}/supplements`, body),
  resign: (
    boxCode: string,
    body: { sample_ids: string[]; request_id?: string; actor?: string; remark?: string },
  ) => postJson<ResignResult>(`/api/receiving/boxes/${encodeURIComponent(boxCode)}/resign`, body),
  claim: (
    receiptNo: string,
    body: { sample_ids?: string[]; actor?: string; remark?: string },
  ) =>
    postJson<ClaimResult>(
      `/api/receiving/receipts/${encodeURIComponent(receiptNo)}/claim`,
      body,
    ),
  sampleState: (sampleId: string) =>
    getJson<SampleState>(`/api/receiving/samples/${encodeURIComponent(sampleId)}/state`),
  startTest: (body: { sample_id?: string; test_id?: number }) =>
    postJson<StartTestResult>('/api/receiving/start-test', body),
  audit: (boxCode: string) =>
    getJson<{ ok: boolean; box_code: string; events: ReceivingEvent[]; conflicts: ConflictRecord[] }>(
      `/api/receiving/audit?box_code=${encodeURIComponent(boxCode)}`,
    ),
}
