import { useEffect, useState } from 'react'

import {
  fetchKnowledgePoint,
  fetchKnowledgePointMistakes,
  fetchKnowledgePoints,
  type KnowledgeMistake,
  type KnowledgePoint,
} from '@/api/knowledge'
import { Button } from '@/components/ui/button'

const PAGE_SIZE = 20

function formatRelative(iso: string) {
  const time = new Date(iso).getTime()
  const diff = Date.now() - time
  const minutes = Math.floor(diff / 60000)
  if (minutes < 1) return '刚刚'
  if (minutes < 60) return `${minutes} 分钟前`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} 小时前`
  const days = Math.floor(hours / 24)
  if (days < 30) return `${days} 天前`
  return new Date(iso).toLocaleDateString('zh-CN')
}

export default function KnowledgePage() {
  const [query, setQuery] = useState('')
  const [debounced, setDebounced] = useState('')
  const [items, setItems] = useState<KnowledgePoint[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const [selected, setSelected] = useState<KnowledgePoint | null>(null)
  const [mistakes, setMistakes] = useState<KnowledgeMistake[]>([])
  const [mistakeTotal, setMistakeTotal] = useState(0)
  const [loadingMistakes, setLoadingMistakes] = useState(false)
  const [showMistakes, setShowMistakes] = useState(false)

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

  async function select(point: KnowledgePoint) {
    setSelected(point)
    setShowMistakes(false)
    setMistakes([])
    setMistakeTotal(0)
    try {
      const fresh = await fetchKnowledgePoint(point.id)
      setSelected(fresh)
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载失败，请重试')
    }
  }

  async function loadMistakes(offset = 0) {
    if (!selected) return
    setLoadingMistakes(true)
    try {
      const data = await fetchKnowledgePointMistakes(selected.id, PAGE_SIZE, offset)
      setMistakes((prev) => (offset === 0 ? data.items : [...prev, ...data.items]))
      setMistakeTotal(data.total)
      setShowMistakes(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : '加载失败，请重试')
    } finally {
      setLoadingMistakes(false)
    }
  }

  return (
    <div className="flex h-full flex-col bg-[#f8f9fa]">
      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-5xl space-y-4 p-4 md:p-6">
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

          <div className="grid gap-4 md:grid-cols-[320px,1fr]">
            <div className="space-y-2">
              {loading ? (
                <p className="rounded-xl border border-[#dee2e6] bg-white p-6 text-center text-sm text-[#868e96]">
                  加载中…
                </p>
              ) : items.length === 0 ? (
                <p className="rounded-xl border border-[#dee2e6] bg-white p-6 text-center text-sm text-[#868e96]">
                  {debounced
                    ? '没有匹配的知识卡'
                    : '还没有记录的错误，去复盘页记录一条'}
                </p>
              ) : (
                <>
                {items.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    onClick={() => select(item)}
                    className={`w-full rounded-xl border p-3 text-left transition-colors ${
                      selected?.id === item.id
                        ? 'border-[#0ca678] bg-[#e6fcf5]'
                        : 'border-[#dee2e6] bg-white hover:bg-[#f1f3f5]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-semibold text-[#212529]">
                        {item.title}
                      </span>
                      <span className="shrink-0 rounded-full bg-[#f1f3f5] px-2 py-0.5 text-xs text-[#495057]">
                        {item.error_type}
                      </span>
                    </div>
                    <p className="mt-1 text-xs text-[#868e96]">
                      {item.occurrence_count} 条句子 · 最近 {formatRelative(item.last_seen_at)}
                    </p>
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
                </>
              )}
            </div>

            <div className="rounded-xl border border-[#dee2e6] bg-white p-4">
              {!selected ? (
                <p className="py-10 text-center text-sm text-[#868e96]">
                  选择左侧卡片查看规则与错题实例
                </p>
              ) : (
                <div>
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="text-base font-semibold text-[#212529]">
                      {selected.title}
                    </h2>
                    <span className="rounded-full bg-[#f1f3f5] px-2 py-0.5 text-xs text-[#495057]">
                      {selected.error_type}
                    </span>
                  </div>
                  <p className="mt-2 text-sm leading-6 text-[#495057]">{selected.rule}</p>
                  <p className="mt-2 text-xs text-[#868e96]">
                    共 {selected.occurrence_count} 条句子犯过，{selected.instance_count} 条例句
                  </p>

                  <div className="mt-3">
                    {!showMistakes ? (
                      <Button
                        onClick={() => loadMistakes(0)}
                        disabled={loadingMistakes}
                        className="h-8 bg-[#0ca678] px-3 text-xs text-white hover:bg-[#12c493]"
                      >
                        {loadingMistakes ? '加载中…' : '查看错误列表'}
                      </Button>
                    ) : (
                      <div className="space-y-2">
                        {mistakes.map((mistake) => (
                          <div
                            key={mistake.id}
                            data-testid="knowledge-instance"
                            className="rounded-lg border border-[#dee2e6] bg-[#f8f9fa] p-2.5"
                          >
                            <p className="text-xs text-[#495057]">
                              {mistake.source_text}
                            </p>
                            {mistake.fragment && (
                              <p className="mt-1 text-xs">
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
                            onClick={() => loadMistakes(mistakes.length)}
                            disabled={loadingMistakes}
                            className="text-xs text-[#0a7053]"
                          >
                            {loadingMistakes ? '加载中…' : '加载更多'}
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}
