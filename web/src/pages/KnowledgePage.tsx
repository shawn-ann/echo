import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

import {
  fetchKnowledgePoint,
  fetchKnowledgePointMistakes,
  fetchKnowledgePoints,
  type KnowledgeMistake,
  type KnowledgePoint,
} from '@/api/knowledge'

const PAGE_SIZE = 20
const INSTANCE_PAGE = 10

function formatRelative(iso: string) {
  const time = new Date(iso).getTime()
  const minutes = Math.floor((Date.now() - time) / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  const days = Math.floor(hours / 24)
  if (days < 30) return `${days} 天前`
  return new Date(iso).toLocaleDateString('zh-CN')
}

function CountMeta({
  point,
  className = '',
}: {
  point: KnowledgePoint
  className?: string
}) {
  return (
    <p className={`text-xs text-[#868e96] ${className}`}>
      错误记录 <span className="text-[#495057]">{point.occurrence_count} 条</span> · 最近{' '}
      {formatRelative(point.last_seen_at)}
    </p>
  )
}

export default function KnowledgePage() {
  const [params, setParams] = useSearchParams()
  const selectedId = params.get('id')

  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [items, setItems] = useState<KnowledgePoint[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [point, setPoint] = useState<KnowledgePoint | null>(null)
  const [pointLoading, setPointLoading] = useState(false)
  const [mistakes, setMistakes] = useState<KnowledgeMistake[]>([])
  const [mistakeTotal, setMistakeTotal] = useState(0)
  const [loadingMistakes, setLoadingMistakes] = useState(false)

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(query), 300)
    return () => window.clearTimeout(timer)
  }, [query])

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    fetchKnowledgePoints(PAGE_SIZE, 0, debounced)
      .then((data) => {
        if (cancelled) return
        setItems(data.items)
        setTotal(data.total)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载失败，请重试')
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [debounced])

  useEffect(() => {
    if (!selectedId) {
      setPoint(null)
      setMistakes([])
      setMistakeTotal(0)
      return
    }
    let cancelled = false
    setPointLoading(true)
    setError(null)
    fetchKnowledgePoint(selectedId)
      .then((data) => {
        if (!cancelled) setPoint(data)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载失败，请重试')
        }
      })
      .finally(() => {
        if (!cancelled) setPointLoading(false)
      })

    setLoadingMistakes(true)
    fetchKnowledgePointMistakes(selectedId, INSTANCE_PAGE, 0)
      .then((data) => {
        if (cancelled) return
        setMistakes(data.items)
        setMistakeTotal(data.total)
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : '加载失败，请重试')
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingMistakes(false)
      })
    return () => {
      cancelled = true
    }
  }, [selectedId])

  async function loadMore() {
    setLoadingMore(true)
    try {
      const data = await fetchKnowledgePoints(PAGE_SIZE, items.length, debounced)
      setItems((prev) => [...prev, ...data.items])
      setTotal(data.total)
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载失败，请重试')
    } finally {
      setLoadingMore(false)
    }
  }

  async function loadMoreMistakes() {
    if (!selectedId) return
    setLoadingMistakes(true)
    try {
      const data = await fetchKnowledgePointMistakes(
        selectedId,
        INSTANCE_PAGE,
        mistakes.length,
      )
      setMistakes((prev) => [...prev, ...data.items])
      setMistakeTotal(data.total)
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载失败，请重试')
    } finally {
      setLoadingMistakes(false)
    }
  }

  if (selectedId) {
    return (
      <div className="flex h-full flex-col bg-[#f8f9fa]">
        <div className="flex-1 overflow-y-auto">
          <div className="mx-auto w-full max-w-3xl space-y-4 p-4 md:p-6">
            <button
              type="button"
              onClick={() => setParams({})}
              className="flex items-center gap-2 text-sm text-[#495057]"
            >
              <span className="grid size-7 place-items-center rounded-full bg-[#f1f3f5] text-[#495057]">
                ‹
              </span>
              返回列表
            </button>

            {error && (
              <div className="rounded-lg border border-[#ffc9c9] bg-[#fff5f5] p-3 text-sm text-[#c92a2a]">
                {error}
              </div>
            )}

            {pointLoading ? (
              <p className="rounded-xl border border-[#dee2e6] bg-white p-8 text-center text-sm text-[#868e96]">
                加载中…
              </p>
            ) : !point ? (
              <p className="rounded-xl border border-[#dee2e6] bg-white p-8 text-center text-sm text-[#868e96]">
                知识卡不存在或已删除
              </p>
            ) : (
              <>
                <div className="rounded-xl border border-[#dee2e6] bg-white p-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <h1 className="text-lg font-semibold text-[#212529]">{point.title}</h1>
                    <span className="rounded-full bg-[#f1f3f5] px-2 py-0.5 text-xs text-[#495057]">
                      {point.error_type}
                    </span>
                  </div>
                  <CountMeta point={point} className="mt-1" />

                  <p className="mt-3 rounded-lg border border-[#dee2e6] bg-[#f8f9fa] p-3 text-sm leading-6 text-[#495057]">
                    {point.rule}
                  </p>

                  {point.example && (
                    <div className="mt-3 rounded-lg border border-[#b2f2e5] bg-[#e6fcf5] p-3">
                      <p className="text-xs font-semibold text-[#0a7053]">AI 示范</p>
                      <p className="mt-1 text-sm text-[#212529]">{point.example.text}</p>
                      {point.example.note && (
                        <p className="mt-1 text-xs text-[#0b6b52]">{point.example.note}</p>
                      )}
                    </div>
                  )}
                </div>

                <div>
                  <h2 className="mb-2 text-sm font-semibold text-[#212529]">错题例句</h2>
                  {loadingMistakes && mistakes.length === 0 ? (
                    <p className="rounded-xl border border-[#dee2e6] bg-white p-6 text-center text-sm text-[#868e96]">
                      加载中…
                    </p>
                  ) : mistakes.length === 0 ? (
                    <p className="rounded-xl border border-[#dee2e6] bg-white p-6 text-center text-sm text-[#868e96]">
                      还没有例句
                    </p>
                  ) : (
                    <div className="space-y-2">
                      {mistakes.map((mistake) => (
                        <div
                          key={mistake.id}
                          data-testid="knowledge-instance"
                          className="rounded-lg border border-[#dee2e6] bg-white p-3 text-sm text-[#495057]"
                        >
                          <p>{mistake.source_text}</p>
                          {mistake.fragment && (
                            <p className="mt-1">
                              <span className="text-[#c92a2a] line-through">
                                {mistake.fragment}
                              </span>
                              {mistake.fix && (
                                <span className="ml-1 text-[#2b8a3e]">→ {mistake.fix}</span>
                              )}
                            </p>
                          )}
                          {mistake.reason && (
                            <p className="mt-1 text-xs text-[#868e96]">{mistake.reason}</p>
                          )}
                        </div>
                      ))}
                      {mistakes.length < mistakeTotal && (
                        <button
                          type="button"
                          onClick={loadMoreMistakes}
                          disabled={loadingMistakes}
                          className="w-full rounded-lg border border-[#ced4da] bg-white px-3 py-2 text-xs text-[#495057] hover:bg-[#f1f3f5] disabled:opacity-50"
                        >
                          {loadingMistakes
                            ? '加载中…'
                            : `加载更多（还有 ${mistakeTotal - mistakes.length} 条）`}
                        </button>
                      )}
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    )
  }

  return (
    <div className="flex h-full flex-col bg-[#f8f9fa]">
      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl space-y-4 p-4 md:p-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-[#212529]">知识库</h1>
              <p className="text-xs text-[#868e96]">
                按最近记录时间排序，共 {total} 条规则
              </p>
            </div>
            <input
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder="搜索规则或说明"
              className="w-full rounded-lg border border-[#ced4da] bg-white px-3 py-2 text-sm text-[#495057] md:w-64"
              aria-label="搜索知识卡"
            />
          </div>

          {error && (
            <div className="rounded-lg border border-[#ffc9c9] bg-[#fff5f5] p-3 text-sm text-[#c92a2a]">
              {error}
            </div>
          )}

          {loading ? (
            <p className="rounded-xl border border-[#dee2e6] bg-white p-8 text-center text-sm text-[#868e96]">
              加载中…
            </p>
          ) : items.length === 0 ? (
            <p className="rounded-xl border border-[#dee2e6] bg-white p-8 text-center text-sm text-[#868e96]">
              {debounced ? '没有匹配的知识卡' : '还没有记录的错误，去复盘页记录一条'}
            </p>
          ) : (
            <div className="space-y-2">
              {items.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => setParams({ id: item.id })}
                  className="flex w-full items-center gap-3 rounded-xl border border-[#dee2e6] bg-white p-3.5 text-left transition-colors hover:bg-[#f8f9fa]"
                >
                  <div className="min-w-0 flex-1">
                    <div className="text-sm font-semibold text-[#212529]">{item.title}</div>
                    <CountMeta point={item} className="mt-0.5" />
                  </div>
                  <span className="shrink-0 rounded-full bg-[#f1f3f5] px-2 py-0.5 text-xs text-[#495057]">
                    {item.error_type}
                  </span>
                  <span className="shrink-0 text-[#adb5bd]">›</span>
                </button>
              ))}
              {items.length < total && (
                <button
                  type="button"
                  onClick={loadMore}
                  disabled={loadingMore}
                  className="w-full rounded-lg border border-[#ced4da] bg-white px-3 py-2 text-xs text-[#495057] hover:bg-[#f1f3f5] disabled:opacity-50"
                >
                  {loadingMore ? '加载中…' : `加载更多（还有 ${total - items.length} 条）`}
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
