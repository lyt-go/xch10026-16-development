/** 班组交接台接口封装：所有动作返回 { ok, message, ... }，业务失败由调用方按 ok 处理。 */
import { request, fetchJson } from './client'

export type HandoverResult = {
  ok: boolean
  message?: string
  code?: string
  duplicated?: boolean
  [key: string]: any
}

async function post<T = HandoverResult>(path: string, body: Record<string, unknown> = {}): Promise<T> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T
}

async function get<T>(path: string): Promise<T> {
  return fetchJson<T>(path)
}

export interface HandoverState {
  scenario: {
    borehole_no: string
    handover_no: string
    round_no: number
    round_label: string
    old_depth_m: number
    corrected_depth_m: number
    archived_total_m: number
    supplement_no: string
    file_id: string
    out_handler: string
    in_handler_default: string
    recorder: string
  }
  packages: any[]
  receipts: any[]
  supplements: any[]
  reviews: any[]
  ledger: any[]
  drilling_logs: any[]
  strata: any[]
  boreholes: any[]
  cumulative: any
  guide: any
}

export function fetchHandoverState(): Promise<HandoverState> {
  return get<HandoverState>('/api/handover/state')
}

export function resetHandoverScenario(): Promise<HandoverResult> {
  return post('/api/handover/reset', {})
}

export function fetchPackage(handoverNo: string): Promise<{ ok: boolean; package: any }> {
  return get(`/api/handover/packages/${encodeURIComponent(handoverNo)}`)
}

export async function downloadRoundFile(handoverNo: string, roundNo: number): Promise<string> {
  const response = await request(
    `/api/handover/packages/${encodeURIComponent(handoverNo)}/download?round_no=${roundNo}`,
  )
  if (!response.ok) throw new Error(`交接文件下载失败（${response.status}），可按原交接号恢复`)
  const blob = await response.blob()
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const match = /filename\*=UTF-8''([^;]+)/.exec(disposition)
  const fileName = match ? decodeURIComponent(match[1]) : `交接文件_第${roundNo}回次.txt`
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = fileName
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
  return fileName
}

export function registerReceipt(body: Record<string, unknown>): Promise<HandoverResult> {
  return post('/api/handover/receipts', body)
}

export function fetchReceiptByHandover(handoverNo: string, roundNo: number) {
  return get(`/api/handover/receipts/by-handover/${encodeURIComponent(handoverNo)}?round_no=${roundNo}`)
}

export function suspendReceipt(receiptNo: string, body: Record<string, unknown> = {}): Promise<HandoverResult> {
  return post(`/api/handover/receipts/${encodeURIComponent(receiptNo)}/suspend`, body)
}

export function confirmReceipt(receiptNo: string, body: Record<string, unknown>): Promise<HandoverResult> {
  return post(`/api/handover/receipts/${encodeURIComponent(receiptNo)}/confirm`, body)
}

export function fetchEligibility(handoverNo: string, roundNo: number) {
  return get(`/api/handover/eligibility/${encodeURIComponent(handoverNo)}/${roundNo}`)
}

export function verifySupplement(supplementNo: string, body: Record<string, unknown> = {}): Promise<HandoverResult> {
  return post(`/api/handover/supplements/${encodeURIComponent(supplementNo)}/verify`, body)
}

export function acceptSupplement(supplementNo: string, body: Record<string, unknown> = {}): Promise<HandoverResult> {
  return post(`/api/handover/supplements/${encodeURIComponent(supplementNo)}/accept`, body)
}

export function createPackage(body: Record<string, unknown>): Promise<HandoverResult> {
  return post('/api/handover/packages', body)
}

export function submitStratumReview(body: Record<string, unknown>): Promise<HandoverResult> {
  return post('/api/handover/stratum-reviews', body)
}

export function fetchHandoverLinks(logId: number | string): Promise<{ ok: boolean; links: any }> {
  return get(`/api/handover/drilling-logs/${logId}/links`)
}
