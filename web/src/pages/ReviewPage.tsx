import { useEffect, useState } from 'react'

import {
  fetchCorrectionsRange,
  normalizeStoredReport,
  type StoredCorrection,
} from '@/api/correction'
import {
  fetchDailyReview,
  generateDailyReview,
  updateReviewCandidate,
  type DailyReviewResponse,
  type ReviewIssue,
} from '@/api/review'
import { Button } from '@/components/ui/button'

function toDateInput(value: Date) {
  const year = value.getFullYear()
  const month = String(value.getMonth() + 1).padStart(2, '0')
  const day = String(value.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function shiftDay(value: string, delta: number) {
  const [year, month, day] = value.split('-').map(Number)
  return toDateInput(new Date(year, month - 1, day + delta))
}

function dayBounds(value: string) {
  const [year, month, day] = value.split('-').map(Number)
  const start = new Date(year, month - 1, day)
  const end = new Date(year, month - 1, day + 1)
  return { from: start.toISOString(), to: end.toISOString() }
}

function formatDay(value: string) {
  const [year, month, day] = value.split('-').map(Number)
  return new Date(year, month - 1, day).toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'short',
  })
}

function severityClass(value: string) {
  if (value === 'Critical') return 'bg-[#fa5252] text-white'
  if (value === 'Minor') return 'bg-[#868e96] text-white'
  return 'bg-[#f08c00] text-white'
}

const REWRITE_LABELS: Record<string, { label: string; color: string }> = {
  formal: { label: '🎩 正式表达', color: 'text-[#7048e8]' },
  casual: { label: '💬 日常表达', color: 'text-[#0b7285]' },
  minimal: { label: '✏️ 最小修正', color: 'text-[#2b8a3e]' },
}

export default function ReviewPage() {
  const timezone =
    Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'
  const [day, setDay] = useState(() => toDateInput(new Date()))
  const [records, setRecords] = useState<StoredCorrection[]>([])
  const [data, setData] = useState<DailyReviewResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [acting, setActing] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [expandedSummary, setExpandedSummary] = useState<Set<number>>(new Set())
  const [expandedCards, setExpandedCards] = useState<Set<number>>(new Set())

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    const { from, to } = dayBounds(day)
    Promise.all([
      fetchCorrectionsRange(from, to, 100),
      fetchDailyReview(day, timezone),
    ])
      .then(([items, review]) => {
        if (cancelled) return
        setRecords(items)
        setData(review)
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
  }, [day, timezone])

  async function generate() {
    setGenerating(true)
    setError(null)
    try {
      setData(await generateDailyReview(day, timezone))
    } catch (err) {
      setError(err instanceof Error ? err.message : '生成失败，请重试')
    } finally {
      setGenerating(false)
    }
  }

  async function act(index: number, action: 'knowledge' | 'mistakes' | 'ignore') {
    const key = `${index}-${action}`
    setActing(key)
    setError(null)
    try {
      setData(await updateReviewCandidate(day, timezone, index, action))
    } catch (err) {
      setError(err instanceof Error ? err.message : '操作失败，请重试')
    } finally {
      setActing(null)
    }
  }

  const review = data?.review ?? null
  const issues = review?.issues ?? []

  return (
    <div className="flex h-full flex-col bg-[#f8f9fa]">
      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl space-y-4 p-4 md:p-6">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setDay(shiftDay(day, -1))}
              className="rounded-lg border border-[#ced4da] bg-white px-2.5 py-1.5 text-[#495057]"
            >
              ‹
            </button>
            <div className="mr-1">
              <div className="text-lg font-semibold text-[#212529]">{formatDay(day)}</div>
              <div className="text-xs text-[#868e96]">按本地时区统计</div>
            </div>
            <button
              type="button"
              onClick={() => setDay(shiftDay(day, 1))}
              className="rounded-lg border border-[#ced4da] bg-white px-2.5 py-1.5 text-[#495057]"
            >
              ›
            </button>
            <button
              type="button"
              onClick={() => setDay(toDateInput(new Date()))}
              className="rounded-lg border border-[#b2f2e5] bg-[#e6fcf5] px-3 py-1.5 text-sm text-[#0a7053]"
            >
              今天
            </button>
            <input
              type="date"
              value={day}
              onChange={(event) => event.target.value && setDay(event.target.value)}
              className="rounded-lg border border-[#ced4da] bg-white px-2 py-1.5 text-sm text-[#495057]"
              aria-label="选择日期"
            />
          </div>

          <div className="flex flex-wrap gap-2">
            <div className="rounded-lg border border-[#dee2e6] bg-white px-3 py-2 text-sm text-[#495057]">
              <b>{data?.correction_count ?? records.length}</b> 次纠错
            </div>
            <div className="rounded-lg border border-[#dee2e6] bg-white px-3 py-2 text-sm text-[#495057]">
              <b>{data?.error_count ?? 0}</b> 个错误
            </div>
          </div>

          {error && (
            <div className="rounded-lg border border-[#ffc9c9] bg-[#fff5f5] p-3 text-sm text-[#c92a2a]">
              {error}
            </div>
          )}

          {loading ? (
            <div className="rounded-xl border border-[#dee2e6] bg-white p-8 text-center text-sm text-[#868e96]">
              加载中…
            </div>
          ) : (
            <>
              {data?.stale && review && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#ffd43b] bg-[#fff9db] px-3 py-2.5 text-sm text-[#8a6d00]">
                  <span>当天新增了纠错，当前总结可能已过期。</span>
                  <Button
                    onClick={generate}
                    disabled={generating}
                    className="h-8 bg-[#0ca678] px-3 text-white hover:bg-[#12c493] disabled:bg-[#99f0d8]"
                  >
                    {generating ? '生成中…' : '重新生成'}
                  </Button>
                </div>
              )}

              {!review ? (
                <div className="rounded-xl border border-[#dee2e6] bg-white p-6 text-center">
                  <p className="text-sm font-semibold text-[#212529]">先看看今天的纠错记录</p>
                  <p className="mt-1 text-sm text-[#868e96]">
                    确认记录无误后，生成当天总结和知识点候选。
                  </p>
                  <Button
                    onClick={generate}
                    disabled={generating || records.length === 0}
                    className="mt-4 h-9 bg-[#0ca678] px-4 text-white hover:bg-[#12c493] disabled:bg-[#99f0d8]"
                  >
                    {generating ? '生成中…' : '生成今日复盘'}
                  </Button>
                  {records.length === 0 && (
                    <p className="mt-2 text-xs text-[#868e96]">当天没有纠错记录</p>
                  )}
                </div>
              ) : (
                <>
                  <div className="rounded-xl border border-[#dee2e6] bg-white p-4">
                    <div className="flex items-start justify-between gap-3">
                      <div>
                        <p className="text-sm font-semibold text-[#212529]">今日总结</p>
                        <p className="mt-2 text-sm leading-6 text-[#495057]">
                          {review.overview}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={generate}
                        disabled={generating}
                        className="shrink-0 rounded-lg border border-[#ced4da] bg-white px-2.5 py-1.5 text-xs text-[#495057] hover:bg-[#f1f3f5] disabled:opacity-50"
                      >
                        {generating ? '生成中…' : '重新生成'}
                      </button>
                    </div>

                    {issues.slice(0, 3).map((issue, index) => {
                      const expanded = expandedSummary.has(index)
                      const examples = expanded ? issue.examples : issue.examples.slice(0, 2)
                      return (
                        <div key={issue.pattern_key} className="mt-4 border-t border-[#f1f3f5] pt-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="grid size-5 place-items-center rounded-full bg-[#f1f3f5] text-xs text-[#495057]">
                              {index + 1}
                            </span>
                            <span className="text-sm font-semibold text-[#212529]">
                              {issue.title}
                            </span>
                            <span className="rounded-full bg-[#fff5f5] px-2 py-0.5 text-xs text-[#c92a2a]">
                              {issue.count} 次
                            </span>
                          </div>
                          <div className="mt-2 space-y-1">
                            {examples.map((example, exampleIndex) => (
                              <p
                                key={`${example.source}-${example.fragment}-${exampleIndex}`}
                                className="rounded-r-md border-l-2 border-[#ced4da] bg-[#f8f9fa] px-2 py-1 text-xs text-[#495057]"
                              >
                                {example.source}
                                {example.fragment && (
                                  <span className="ml-2 text-[#c92a2a] line-through">
                                    {example.fragment}
                                  </span>
                                )}
                                {example.fix && <span className="ml-1 text-[#2b8a3e]">→ {example.fix}</span>}
                              </p>
                            ))}
                          </div>
                          {issue.examples.length > 2 && (
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedSummary((prev) => {
                                  const next = new Set(prev)
                                  if (next.has(index)) next.delete(index)
                                  else next.add(index)
                                  return next
                                })
                              }
                              className="mt-1 text-xs text-[#0a7053]"
                            >
                              {expanded ? '收起' : `展开其余 ${issue.examples.length - 2} 条`}
                            </button>
                          )}
                          <p className="mt-1 text-xs text-[#868e96]">{issue.advice}</p>
                        </div>
                      )
                    })}

                    {issues.length > 3 && (
                      <p className="mt-3 text-xs text-[#868e96]">
                        还有 {issues.length - 3} 类问题，见下方知识点候选。
                      </p>
                    )}

                    {review.suggestions.length > 0 && (
                      <div className="mt-4 border-t border-[#f1f3f5] pt-3">
                        <p className="text-sm font-semibold text-[#212529]">建议练习</p>
                        <ul className="mt-1 list-disc space-y-1 pl-5 text-xs text-[#495057]">
                          {review.suggestions.map((item) => (
                            <li key={item}>{item}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                  </div>

                  <div className="rounded-xl border border-[#dee2e6] bg-white p-4">
                    <p className="text-sm font-semibold text-[#212529]">
                      今天识别到的知识点
                      <span className="ml-2 rounded-full bg-[#e6fcf5] px-2 py-0.5 text-xs text-[#0a7053]">
                        {issues.length} 个候选
                      </span>
                    </p>
                    {issues.length === 0 ? (
                      <p className="mt-3 text-sm text-[#868e96]">今天没有需要沉淀的知识点。</p>
                    ) : (
                      <div className="mt-3 space-y-3">
                        {issues.map((issue, index) => (
                          <KnowledgeCard
                            key={issue.pattern_key}
                            issue={issue}
                            index={index}
                            expanded={expandedCards.has(index)}
                            acting={acting}
                            onToggle={() =>
                              setExpandedCards((prev) => {
                                const next = new Set(prev)
                                if (next.has(index)) next.delete(index)
                                else next.add(index)
                                return next
                              })
                            }
                            onAct={(action) => act(index, action)}
                          />
                        ))}
                      </div>
                    )}
                  </div>
                </>
              )}
            </>
          )}

          <div>
            <div className="mb-2 flex items-baseline justify-between">
              <h2 className="text-sm font-semibold text-[#212529]">当天纠错记录</h2>
              <span className="text-xs text-[#868e96]">{records.length} 条 · 按时间排序</span>
            </div>
            {records.length === 0 ? (
              <p className="rounded-xl border border-[#dee2e6] bg-white p-6 text-center text-sm text-[#868e96]">
                当天没有纠错记录。
              </p>
            ) : (
              <div className="space-y-3">
                {records.map((record) => (
                  <RecordCard key={record.id} record={record} />
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

function KnowledgeCard({
  issue,
  index,
  expanded,
  acting,
  onToggle,
  onAct,
}: {
  issue: ReviewIssue
  index: number
  expanded: boolean
  acting: string | null
  onToggle: () => void
  onAct: (action: 'knowledge' | 'mistakes' | 'ignore') => void
}) {
  const examples = expanded ? issue.examples : issue.examples.slice(0, 2)
  const added = issue.status === 'added'
  const existing = issue.status === 'existing'
  const ignored = issue.status === 'ignored'
  const mistakes = issue.status === 'mistakes'

  return (
    <div className="rounded-lg border border-[#dee2e6] p-3">
      <div className="flex items-start justify-between gap-3">
        <p className="text-sm font-semibold text-[#212529]">{issue.title}</p>
        {added ? (
          <span className="rounded-full bg-[#e6fcf5] px-2 py-0.5 text-xs text-[#0a7053]">
            ✓ 已加入知识库
          </span>
        ) : existing ? (
          <span className="rounded-full bg-[#f3f0ff] px-2 py-0.5 text-xs text-[#7048e8]">
            已在知识库
          </span>
        ) : (
          <span className="rounded-full bg-[#e6fcf5] px-2 py-0.5 text-xs text-[#0a7053]">
            新知识点
          </span>
        )}
      </div>
      <p className="mt-1 text-xs leading-5 text-[#495057]">
        {issue.rule}
        <span className="ml-1 text-[#c92a2a]">今天出现 {issue.count} 次</span>
      </p>
      <ul className="mt-2 space-y-1">
        {examples.map((example, exampleIndex) => (
          <li
            key={`${example.source}-${exampleIndex}`}
            className="rounded-md bg-[#f8f9fa] px-2 py-1 text-xs text-[#495057]"
          >
            {example.source}
          </li>
        ))}
      </ul>
      {issue.examples.length > 2 && (
        <button type="button" onClick={onToggle} className="mt-1 text-xs text-[#0a7053]">
          {expanded ? '收起' : `展开全部 ${issue.examples.length} 条`}
        </button>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {!added && !existing && !ignored && (
          <Button
            onClick={() => onAct('knowledge')}
            disabled={acting === `${index}-knowledge`}
            className="h-7 bg-[#0ca678] px-2.5 text-xs text-white hover:bg-[#12c493]"
          >
            加入知识库
          </Button>
        )}
        {!ignored && !mistakes && (
          <Button
            variant="outline"
            onClick={() => onAct('mistakes')}
            disabled={acting === `${index}-mistakes`}
            className="h-7 border-[#ced4da] bg-white px-2.5 text-xs text-[#495057] hover:bg-[#f1f3f5]"
          >
            {mistakes ? '已加入错题集' : '加入错题集'}
          </Button>
        )}
        {!ignored && !added && !existing && (
          <button
            type="button"
            onClick={() => onAct('ignore')}
            disabled={acting === `${index}-ignore`}
            className="text-xs text-[#868e96] hover:text-[#495057]"
          >
            忽略
          </button>
        )}
        {ignored && <span className="text-xs text-[#868e96]">已忽略</span>}
        {mistakes && <span className="text-xs text-[#0a7053]">已加入错题集</span>}
      </div>
    </div>
  )
}

function RecordCard({ record }: { record: StoredCorrection }) {
  const report = normalizeStoredReport(record.report)
  return (
    <div className="rounded-xl border border-[#dee2e6] bg-white p-3">
      <p className="text-sm font-semibold text-[#212529]">{record.source_text}</p>
      <div className="mt-2 rounded-lg border border-[#dee2e6] p-3">
        <p className="mb-2 text-sm font-semibold text-[#343a40]">错误分析</p>
        {report.errors.length === 0 ? (
          <p className="text-sm text-[#0a7053]">未发现需要修正的问题。</p>
        ) : (
          <div className="space-y-2">
            {report.errors.map((error, index) => (
              <div
                key={`${record.id}-${index}-${error.fragment}`}
                className="rounded-lg border border-[#dee2e6] border-l-4 border-l-[#fa5252] p-2.5"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <span className={`rounded px-1.5 py-0.5 text-xs ${severityClass(error.severity)}`}>
                    {error.severity}
                  </span>
                  <span className="rounded bg-[#f1f3f5] px-1.5 py-0.5 text-xs text-[#495057]">
                    {error.type}
                  </span>
                  <span className="text-sm font-medium text-[#c92a2a] line-through">
                    {error.fragment}
                  </span>
                </div>
                <p className="mt-1 text-xs text-[#495057]">{error.reason}</p>
                <p className="mt-0.5 text-xs font-medium text-[#2b8a3e]">✅ {error.fix}</p>
              </div>
            ))}
          </div>
        )}
      </div>
      <div className="mt-2 space-y-2">
        {Object.entries(REWRITE_LABELS).map(([key, meta]) => {
          const rewrite = report.rewrites[key as keyof typeof report.rewrites]
          if (!rewrite) return null
          return (
            <div key={key} className="rounded-lg border border-dashed border-[#0ca678] bg-[#f0fdfa] p-2.5">
              <p className={`text-xs font-semibold ${meta.color}`}>{meta.label}</p>
              <p className="mt-1 whitespace-pre-wrap text-xs text-[#212529]">{rewrite.text}</p>
              {rewrite.note && <p className="mt-1 text-xs text-[#868e96]">{rewrite.note}</p>}
            </div>
          )
        })}
      </div>
    </div>
  )
}
