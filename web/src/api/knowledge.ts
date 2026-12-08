import { http } from './client'

export interface KnowledgeExample {
  text: string
  note: string
}

export interface KnowledgePoint {
  id: string
  pattern_key: string
  title: string
  rule: string
  error_type: string
  example: KnowledgeExample | null
  occurrence_count: number
  instance_count: number
  first_seen_at: string
  last_seen_at: string
}

export interface KnowledgeMistake {
  id: string
  source_text: string
  fragment: string
  fix: string
  reason: string
  correction_id: string | null
  created_at: string
}

export interface KnowledgePointsResponse {
  items: KnowledgePoint[]
  total: number
}

export interface MistakesResponse {
  items: KnowledgeMistake[]
  total: number
}

export function fetchKnowledgePoints(
  limit = 20,
  offset = 0,
  q = '',
): Promise<KnowledgePointsResponse> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })
  if (q.trim()) params.set('q', q.trim())
  return http.get<KnowledgePointsResponse>(`/knowledge-points?${params.toString()}`)
}

export function fetchKnowledgePoint(id: string): Promise<KnowledgePoint> {
  return http.get<KnowledgePoint>(`/knowledge-points/${id}`)
}

export function fetchKnowledgePointMistakes(
  id: string,
  limit = 10,
  offset = 0,
): Promise<MistakesResponse> {
  const params = new URLSearchParams({
    limit: String(limit),
    offset: String(offset),
  })
  return http.get<MistakesResponse>(
    `/knowledge-points/${id}/mistakes?${params.toString()}`,
  )
}
