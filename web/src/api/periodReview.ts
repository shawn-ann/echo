import { http } from './client'
import type { ReviewExample } from './review'

export type ReviewPeriod = 'week' | 'month'

export type PeriodHistoryStatus =
  | 'no_corrections'
  | 'not_reviewed'
  | 'reviewed'
  | 'stale'

export type PeriodReviewAction = 'none' | 'recorded' | 'ignored'

export interface PeriodDayStat {
  date: string
  correction_count: number
  error_count: number
}

export interface PeriodReviewIssue {
  pattern_key: string
  type: string
  title: string
  rule: string
  count: number
  advice: string
  examples: ReviewExample[]
  knowledge_point_id: string | null
  knowledge_exists: boolean
  review_action: PeriodReviewAction
}

export interface PeriodReviewSummary {
  overview: string
  issues: PeriodReviewIssue[]
  suggestions: string[]
}

export interface PeriodReviewResponse {
  period: ReviewPeriod
  period_start: string
  period_end: string
  timezone: string
  correction_count: number
  error_count: number
  days_with_corrections: number
  days: PeriodDayStat[]
  review: PeriodReviewSummary | null
  stale: boolean
  generated_at: string | null
}

export interface PeriodHistoryItem {
  period_start: string
  period_end: string
  status: PeriodHistoryStatus
  correction_count: number
  error_count: number
  generated_at: string | null
  sedimented: number
  candidate_total: number
}

export interface PeriodHistoryResponse {
  items: PeriodHistoryItem[]
  has_more: boolean
  next_offset: number | null
}

export async function fetchPeriodReview(
  period: ReviewPeriod,
  periodStart: string,
  timezone: string,
): Promise<PeriodReviewResponse> {
  const params = new URLSearchParams({
    period_start: periodStart,
    timezone,
  })
  return http.get<PeriodReviewResponse>(
    `/reviews/periods/${period}?${params.toString()}`,
  )
}

export async function generatePeriodReview(
  period: ReviewPeriod,
  periodStart: string,
  timezone: string,
): Promise<PeriodReviewResponse> {
  return http.post<PeriodReviewResponse>(`/reviews/periods/${period}/generate`, {
    period_start: periodStart,
    timezone,
  })
}

export async function updatePeriodCandidate(
  period: ReviewPeriod,
  periodStart: string,
  timezone: string,
  patternKey: string,
  action: 'record' | 'ignore',
): Promise<PeriodReviewResponse> {
  return http.post<PeriodReviewResponse>(
    `/reviews/periods/${period}/candidate`,
    {
      period_start: periodStart,
      timezone,
      pattern_key: patternKey,
      action,
    },
  )
}

export async function fetchPeriodHistory(
  period: ReviewPeriod,
  timezone: string,
  offset = 0,
  limit = 10,
): Promise<PeriodHistoryResponse> {
  const params = new URLSearchParams({
    timezone,
    limit: String(limit),
    offset: String(offset),
  })
  return http.get<PeriodHistoryResponse>(
    `/reviews/periods/${period}/history?${params.toString()}`,
  )
}
