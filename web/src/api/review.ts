import { http } from './client'

export interface ReviewExample {
  source: string
  fragment: string
  fix: string
  correction_id: string | null
}

export interface ReviewIssue {
  pattern_key: string
  type: string
  title: string
  rule: string
  count: number
  advice: string
  examples: ReviewExample[]
  status: 'pending' | 'existing' | 'added' | 'mistakes' | 'ignored'
  knowledge_point_id: string | null
}

export interface ReviewSummary {
  overview: string
  issues: ReviewIssue[]
  suggestions: string[]
}

export interface DailyReviewResponse {
  date: string
  timezone: string
  correction_count: number
  error_count: number
  review: ReviewSummary | null
  stale: boolean
  generated_at: string | null
}

export async function fetchDailyReview(
  date: string,
  timezone: string,
): Promise<DailyReviewResponse> {
  const params = new URLSearchParams({ date, timezone })
  return http.get<DailyReviewResponse>(`/reviews/daily?${params.toString()}`)
}

export async function generateDailyReview(
  date: string,
  timezone: string,
): Promise<DailyReviewResponse> {
  return http.post<DailyReviewResponse>('/reviews/daily/generate', {
    date,
    timezone,
  })
}

export async function updateReviewCandidate(
  date: string,
  timezone: string,
  index: number,
  action: 'knowledge' | 'mistakes' | 'ignore',
): Promise<DailyReviewResponse> {
  return http.post<DailyReviewResponse>('/reviews/daily/candidate', {
    date,
    timezone,
    index,
    action,
  })
}
