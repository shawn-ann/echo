import { useEffect, useMemo, useRef, useState } from 'react'

import {
  fetchCorrectionsPage,
  normalizeStoredReport,
  type StoredCorrection,
} from '@/api/correction'
import {
  fetchPeriodHistory,
  fetchPeriodReview,
  generatePeriodReview,
  updatePeriodCandidate,
  type PeriodHistoryItem,
  type PeriodHistoryStatus,
  type PeriodReviewIssue,
  type PeriodReviewResponse,
  type ReviewPeriod,
} from '@/api/periodReview'
import { Button } from '@/components/ui/button'

const REGENERATE_CONFIRM =
  '重新生成会重新调用 LLM，并重置本次未处理的忽略状态，继续吗？'

function toDateInput(value: Date) {
  const year = value.getFullYear()
  const month = String(value.getMonth() + 1).padStart(2, '0')
  const day = String(value.getDate()).padStart(2, '0')
  return `${year}-${month}-${day}`
}

function parseDateInput(value: string) {
  const [year, month, day] = value.split('-').map(Number)
  return new Date(year, month - 1, day)
}

function addDays(value: string, delta: number) {
  const date = parseDateInput(value)
  date.setDate(date.getDate() + delta)
  return toDateInput(date)
}

function normalizePeriodStart(period: ReviewPeriod, value: string) {
  const date = parseDateInput(value)
  if (period === 'week') {
    const daysSinceMonday = (date.getDay() + 6) % 7
    date.setDate(date.getDate() - daysSinceMonday)
    return toDateInput(date)
  }
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-01`
}

function currentPeriodStart(period: ReviewPeriod) {
  return normalizePeriodStart(period, toDateInput(new Date()))
}

function shiftPeriod(period: ReviewPeriod, start: string, delta: number) {
  if (period === 'week') return addDays(start, delta * 7)
  const date = parseDateInput(start)
  date.setDate(1)
  date.setMonth(date.getMonth() + delta)
  return toDateInput(date)
}

function periodEnd(period: ReviewPeriod, start: string) {
  if (period === 'week') return addDays(start, 6)
  const date = parseDateInput(start)
  return toDateInput(new Date(date.getFullYear(), date.getMonth() + 1, 0))
}

function dayBounds(value: string) {
  const [year, month, day] = value.split('-').map(Number)
  const start = new Date(year, month - 1, day)
  const end = new Date(year, month - 1, day + 1)
  return { from: start.toISOString(), to: end.toISOString() }
}

function formatLongDate(value: string) {
  const [year, month, day] = value.split('-').map(Number)
  return `${year}年${month}月${day}日`
}

function formatMonthTitle(value: string) {
  const [year, month] = value.split('-').map(Number)
  return `${year}年${month}月`
}

function formatShortMd(value: string) {
  const [, month, day] = value.split('-')
  return `${month}/${day}`
}

function formatWeekRange(start: string, end: string) {
  return `${formatShortMd(start)}–${formatShortMd(end)}`
}

function formatDayShort(value: string) {
  const [year, month, day] = value.split('-').map(Number)
  const weekdays = ['周日', '周一', '周二', '周三', '周四', '周五', '周六']
  const weekday = weekdays[new Date(year, month - 1, day).getDay()]
  return `${month}月${day}日（${weekday}）`
}

function formatGeneratedAt(value: string) {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  const month = date.getMonth() + 1
  const day = date.getDate()
  const hour = String(date.getHours()).padStart(2, '0')
  const minute = String(date.getMinutes()).padStart(2, '0')
  return `${month}月${day}日 ${hour}:${minute}`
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

const STATUS_META: Record<
  PeriodHistoryStatus,
  { label: string; className: string }
> = {
  no_corrections: {
    label: '无纠错',
    className: 'bg-[#f1f3f5] text-[#868e96]',
  },
  not_reviewed: {
    label: '未复盘',
    className: 'bg-[#fff4e6] text-[#e8590c]',
  },
  reviewed: {
    label: '已复盘',
    className: 'bg-[#d3f9d8] text-[#2b8a3e]',
  },
  stale: {
    label: '有新增',
    className: 'bg-[#fff3bf] text-[#8a6d00]',
  },
}

function deriveStatus(data: PeriodReviewResponse): PeriodHistoryStatus {
  if (data.correction_count === 0) return 'no_corrections'
  if (!data.review) return 'not_reviewed'
  if (data.stale) return 'stale'
  return 'reviewed'
}

function StatusBadge({
  status,
  compact = false,
}: {
  status: PeriodHistoryStatus
  compact?: boolean
}) {
  const meta = STATUS_META[status]
  return (
    <span
      aria-label={`状态：${meta.label}`}
      className={`inline-flex shrink-0 items-center whitespace-nowrap rounded-full font-medium ${meta.className} ${
        compact ? 'px-1.5 py-0.5 text-[10px]' : 'px-2 py-0.5 text-[11px]'
      }`}
    >
      {meta.label}
    </span>
  )
}

function isRecorded(issue: PeriodReviewIssue) {
  return issue.review_action === 'recorded'
}

function isIgnored(issue: PeriodReviewIssue) {
  return issue.review_action === 'ignored'
}

function sedimentedCount(issues: PeriodReviewIssue[]) {
  return issues.filter(
    (issue) => issue.knowledge_exists || issue.review_action === 'recorded',
  ).length
}

export default function ReviewPage() {
  const timezone =
    Intl.DateTimeFormat().resolvedOptions().timeZone || 'Asia/Shanghai'
  const [period, setPeriod] = useState<ReviewPeriod>('week')
  const [selectedStarts, setSelectedStarts] = useState<
    Record<ReviewPeriod, string>
  >(() => ({
    week: currentPeriodStart('week'),
    month: currentPeriodStart('month'),
  }))
  const selectedStart = selectedStarts[period]

  const [data, setData] = useState<PeriodReviewResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [actingKey, setActingKey] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reloadKey, setReloadKey] = useState(0)

  const [historyItems, setHistoryItems] = useState<PeriodHistoryItem[]>([])
  const [historyHasMore, setHistoryHasMore] = useState(false)
  const [historyLoading, setHistoryLoading] = useState(true)
  const [historyLoadingMore, setHistoryLoadingMore] = useState(false)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const [historyVersion, setHistoryVersion] = useState(0)
  const historyGenerationRef = useRef(0)

  const selectionKey = `${period}|${selectedStart}`
  const selectionRef = useRef(selectionKey)
  selectionRef.current = selectionKey

  useEffect(() => {
    let cancelled = false
    setLoading(true)
    setError(null)
    setData(null)

    fetchPeriodReview(period, selectedStart, timezone)
      .then((result) => {
        if (!cancelled) setData(result)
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
  }, [period, selectedStart, timezone, reloadKey])

  useEffect(() => {
    let cancelled = false
    const generation = ++historyGenerationRef.current
    setHistoryLoading(true)
    setHistoryLoadingMore(false)
    setHistoryError(null)
    setHistoryItems([])
    setHistoryHasMore(false)

    fetchPeriodHistory(period, timezone, 0, 10)
      .then((result) => {
        if (cancelled || historyGenerationRef.current !== generation) return
        setHistoryItems(result.items)
        setHistoryHasMore(result.has_more)
      })
      .catch((err) => {
        if (cancelled || historyGenerationRef.current !== generation) return
        setHistoryError(err instanceof Error ? err.message : '历史加载失败')
      })
      .finally(() => {
        if (cancelled || historyGenerationRef.current !== generation) return
        setHistoryLoading(false)
      })

    return () => {
      cancelled = true
    }
  }, [period, timezone, historyVersion])

  async function loadMoreHistory() {
    if (historyLoadingMore || !historyHasMore) return
    const generation = historyGenerationRef.current
    setHistoryLoadingMore(true)
    setHistoryError(null)
    try {
      const result = await fetchPeriodHistory(
        period,
        timezone,
        historyItems.length,
        10,
      )
      if (historyGenerationRef.current !== generation) return
      setHistoryItems((prev) => {
        const seen = new Set(prev.map((item) => item.period_start))
        return [
          ...prev,
          ...result.items.filter((item) => !seen.has(item.period_start)),
        ]
      })
      setHistoryHasMore(result.has_more)
    } catch (err) {
      if (historyGenerationRef.current === generation) {
        setHistoryError(err instanceof Error ? err.message : '加载更多失败')
      }
    } finally {
      if (historyGenerationRef.current === generation) {
        setHistoryLoadingMore(false)
      }
    }
  }

  async function generate() {
    if (data?.review && !window.confirm(REGENERATE_CONFIRM)) return
    const key = selectionKey
    const startForRequest = data?.period_start ?? selectedStart
    setGenerating(true)
    setError(null)
    try {
      const result = await generatePeriodReview(
        period,
        startForRequest,
        timezone,
      )
      if (selectionRef.current === key) {
        setData(result)
      }
      setHistoryVersion((value) => value + 1)
    } catch (err) {
      if (selectionRef.current === key) {
        setError(err instanceof Error ? err.message : '生成失败，请重试')
      }
    } finally {
      setGenerating(false)
    }
  }

  async function actCandidate(
    patternKey: string,
    action: 'record' | 'ignore',
  ) {
    if (actingKey) return
    const key = selectionKey
    const startForRequest = data?.period_start ?? selectedStart
    setActingKey(`${patternKey}:${action}`)
    setError(null)
    try {
      const result = await updatePeriodCandidate(
        period,
        startForRequest,
        timezone,
        patternKey,
        action,
      )
      if (selectionRef.current === key) {
        setData(result)
      }
      setHistoryVersion((value) => value + 1)
    } catch (err) {
      if (selectionRef.current === key) {
        setError(err instanceof Error ? err.message : '操作失败，请重试')
      }
    } finally {
      setActingKey(null)
    }
  }

  const isWeek = period === 'week'
  const currentStart = currentPeriodStart(period)
  const isCurrent = selectedStart === currentStart
  const periodLabel = isCurrent
    ? isWeek
      ? '本周'
      : '本月'
    : isWeek
      ? '该周'
      : '该月'
  const periodTitle = isWeek
    ? `${formatLongDate(selectedStart)} – ${formatLongDate(periodEnd(period, selectedStart))}`
    : formatMonthTitle(selectedStart)
  const periodSubtitle = isWeek
    ? selectedStart.slice(0, 4) !== periodEnd(period, selectedStart).slice(0, 4)
      ? `${periodLabel} · 周一至周日（跨年自然周）`
      : `${periodLabel} · 周一至周日`
    : `${periodLabel} · 自然月`

  const nextStart = shiftPeriod(period, selectedStart, 1)
  const nextDisabled = nextStart > currentStart

  const review = data?.review ?? null
  const issues = review?.issues ?? []
  const status = data ? deriveStatus(data) : null
  const sedimented = sedimentedCount(issues)

  const historyGroups = useMemo(() => {
    const groups: Array<{ title: string; items: PeriodHistoryItem[] }> = []
    for (const item of historyItems) {
      const title = formatMonthTitle(item.period_start)
      const last = groups[groups.length - 1]
      if (last && last.title === title) last.items.push(item)
      else groups.push({ title, items: [item] })
    }
    return groups
  }, [historyItems])

  function changePeriod(delta: number) {
    const next = shiftPeriod(period, selectedStart, delta)
    if (delta > 0 && next > currentStart) return
    setSelectedStarts((prev) => ({ ...prev, [period]: next }))
  }

  function goCurrent() {
    setSelectedStarts((prev) => ({ ...prev, [period]: currentStart }))
  }

  function selectHistoryItem(item: PeriodHistoryItem) {
    setSelectedStarts((prev) => ({ ...prev, [period]: item.period_start }))
  }

  return (
    <div className="flex h-full min-w-0 flex-col bg-[#f8f9fa] text-[#212529]">
      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-[1080px] p-4 md:p-6">
          <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_270px] lg:items-start lg:gap-5">
            <div className="min-w-0">
              <div
                role="tablist"
                aria-label="复盘周期"
                className="mb-4 inline-flex gap-0.5 rounded-[10px] border border-[#dee2e6] bg-white p-0.5"
              >
                <button
                  type="button"
                  role="tab"
                  id="review-tab-week"
                  aria-selected={period === 'week'}
                  aria-controls="review-panel"
                  onClick={() => setPeriod('week')}
                  className={`flex-1 rounded-lg px-4 py-1.5 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40 ${
                    period === 'week'
                      ? 'bg-[#0ca678] text-white'
                      : 'text-[#495057] hover:bg-[#f1f3f5]'
                  }`}
                >
                  周复盘
                </button>
                <button
                  type="button"
                  role="tab"
                  id="review-tab-month"
                  aria-selected={period === 'month'}
                  aria-controls="review-panel"
                  onClick={() => setPeriod('month')}
                  className={`flex-1 rounded-lg px-4 py-1.5 text-[13px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40 ${
                    period === 'month'
                      ? 'bg-[#0ca678] text-white'
                      : 'text-[#495057] hover:bg-[#f1f3f5]'
                  }`}
                >
                  月复盘
                </button>
              </div>

              <div
                role="tabpanel"
                id="review-panel"
                aria-labelledby={`review-tab-${period}`}
              >
              <div className="mb-2 flex flex-wrap items-center gap-2.5">
                <button
                  type="button"
                  aria-label={isWeek ? '上一周' : '上一月'}
                  onClick={() => changePeriod(-1)}
                  className="rounded-lg border border-[#ced4da] bg-white px-2.5 py-1 text-[13px] text-[#495057] hover:bg-[#f1f3f5] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40"
                >
                  ‹
                </button>
                <div className="min-w-0">
                  <div
                    data-testid="period-title"
                    className="text-[17px] font-semibold tracking-tight text-[#212529] sm:text-[22px]"
                  >
                    {periodTitle}
                  </div>
                  <div className="mt-0.5 text-xs text-[#868e96]">
                    {periodSubtitle}
                  </div>
                </div>
                <button
                  type="button"
                  aria-label={isWeek ? '下一周' : '下一月'}
                  onClick={() => changePeriod(1)}
                  disabled={nextDisabled}
                  className="rounded-lg border border-[#ced4da] bg-white px-2.5 py-1 text-[13px] text-[#495057] hover:bg-[#f1f3f5] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  ›
                </button>
                <button
                  type="button"
                  aria-label={isWeek ? '回到本周' : '回到本月'}
                  onClick={goCurrent}
                  className="rounded-lg border border-[#b2f2e5] bg-[#e6fcf5] px-2.5 py-1 text-xs text-[#0a7053] hover:bg-[#d3f9f0] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40"
                >
                  {isWeek ? '回到本周' : '回到本月'}
                </button>
              </div>

              {error && (
                <div className="mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#ffc9c9] bg-[#fff5f5] p-3 text-sm text-[#c92a2a]">
                  <span>{error}</span>
                  {!data && (
                    <Button
                      variant="outline"
                      size="sm"
                      onClick={() => setReloadKey((value) => value + 1)}
                      className="border-[#ffa8a8] bg-white text-[#c92a2a] hover:bg-[#fff5f5]"
                    >
                      重试
                    </Button>
                  )}
                </div>
              )}

              {loading ? (
                <div className="rounded-2xl border border-[#dee2e6] bg-white p-8 text-center text-sm text-[#868e96]">
                  加载中…
                </div>
              ) : !data ? (
                !error && (
                  <div className="rounded-2xl border border-[#dee2e6] bg-white p-8 text-center text-sm text-[#868e96]">
                    暂无数据
                  </div>
                )
              ) : (
                <>
                  <div
                    data-testid="period-status"
                    className="mb-3.5 flex flex-wrap items-center gap-2"
                  >
                    {status && <StatusBadge status={status} />}
                    {data.generated_at && (
                      <span className="text-xs text-[#868e96]">
                        生成于 {formatGeneratedAt(data.generated_at)}
                      </span>
                    )}
                  </div>

                  {data.stale && review && (
                    <div className="mb-3 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#ffd43b] bg-[#fff9db] px-3 py-2 text-xs text-[#8a6d00]">
                      <span>
                        {periodLabel}有新增纠错，当前总结可能已过期。
                      </span>
                      <button
                        type="button"
                        onClick={generate}
                        disabled={generating}
                        className="rounded-lg border border-[#ffd43b] bg-white px-2.5 py-1 text-[11px] font-medium text-[#8a6d00] hover:bg-[#fff3bf] disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#fab005]/40"
                      >
                        {generating ? '生成中…' : '重新生成'}
                      </button>
                    </div>
                  )}

                  <div className="mb-3.5 flex flex-wrap gap-2">
                    <div className="rounded-lg border border-[#dee2e6] bg-white px-2.5 py-1.5 text-xs text-[#495057]">
                      <b className="text-sm text-[#212529]">
                        {data.days_with_corrections}
                      </b>{' '}
                      天
                    </div>
                    <div className="rounded-lg border border-[#dee2e6] bg-white px-2.5 py-1.5 text-xs text-[#495057]">
                      <b className="text-sm text-[#212529]">
                        {data.correction_count}
                      </b>{' '}
                      次纠错
                    </div>
                    <div className="rounded-lg border border-[#dee2e6] bg-white px-2.5 py-1.5 text-xs text-[#495057]">
                      <b className="text-sm text-[#212529]">
                        {data.error_count}
                      </b>{' '}
                      个错误
                    </div>
                  </div>

                  <section className="mb-4 rounded-2xl border border-[#dee2e6] bg-white p-4 sm:p-[18px]">
                    <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                      <h2 className="text-[13px] font-semibold text-[#212529]">
                        {periodLabel}复盘
                      </h2>
                      {review && (
                        <button
                          type="button"
                          onClick={generate}
                          disabled={generating}
                          className="rounded-lg border border-[#ced4da] bg-white px-2.5 py-1 text-[11px] font-medium text-[#343a40] hover:bg-[#f1f3f5] disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40"
                        >
                          {generating ? '生成中…' : '重新生成'}
                        </button>
                      )}
                    </div>

                    {!review ? (
                      <div className="py-3 text-center">
                        <p className="text-sm font-semibold text-[#212529]">
                          {data.correction_count === 0
                            ? `${periodLabel}没有纠错记录`
                            : `还没有${periodLabel}复盘`}
                        </p>
                        {data.correction_count > 0 && (
                          <p className="mt-1 text-xs text-[#868e96]">
                            根据{periodLabel} {data.correction_count} 次纠错，生成总结和知识点候选。
                          </p>
                        )}
                        <Button
                          onClick={generate}
                          disabled={generating || data.correction_count === 0}
                          className="mt-4 h-9 bg-[#0ca678] px-4 text-white hover:bg-[#12c493] disabled:bg-[#99f0d8]"
                        >
                          {generating
                            ? '生成中…'
                            : `生成${periodLabel}复盘`}
                        </Button>
                      </div>
                    ) : (
                      <>
                        <p className="mb-3 text-[13px] leading-7 text-[#495057]">
                          {review.overview}
                        </p>
                        {review.issues.map((issue, index) => (
                          <IssueBlock
                            key={`${data.period_start}-${issue.pattern_key}`}
                            issue={issue}
                            index={index}
                          />
                        ))}
                        {review.suggestions.length > 0 && (
                          <div className="mt-3 border-t border-[#f1f3f5] pt-2.5">
                            <p className="mb-1 text-xs font-semibold text-[#212529]">
                              建议练习
                            </p>
                            <ul className="space-y-1 text-xs leading-6 text-[#495057]">
                              {review.suggestions.map((item) => (
                                <li key={item}>· {item}</li>
                              ))}
                            </ul>
                          </div>
                        )}
                      </>
                    )}
                  </section>

                  {review && (
                    <section className="mb-4 rounded-2xl border border-[#dee2e6] bg-white p-4 sm:p-[18px]">
                      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
                        <h2 className="text-[13px] font-semibold text-[#212529]">
                          知识点候选
                        </h2>
                        <span className="text-xs text-[#495057]">
                          已沉淀 {sedimented}/{issues.length}
                        </span>
                      </div>
                      {issues.length === 0 ? (
                        <p className="text-xs text-[#868e96]">
                          {periodLabel}没有需要沉淀的知识点。
                        </p>
                      ) : (
                        <div className="space-y-2.5">
                          {issues.map((issue) => (
                            <CandidateCard
                              key={`${data.period_start}-${issue.pattern_key}`}
                              issue={issue}
                              actingKey={actingKey}
                              onAct={(action) =>
                                actCandidate(issue.pattern_key, action)
                              }
                            />
                          ))}
                        </div>
                      )}
                    </section>
                  )}

                  <section className="mb-0 rounded-2xl border border-[#dee2e6] bg-white p-4 sm:p-[18px]">
                    <h2 className="mb-2 text-[13px] font-semibold text-[#212529]">
                      {periodLabel}纠错记录
                    </h2>
                    {data.days.length === 0 ? (
                      <p className="text-xs text-[#868e96]">暂无纠错记录。</p>
                    ) : (
                      <div>
                        {data.days.map((day) => (
                          <DayRecordRow
                            key={`${data.period_start}-${day.date}-${data.generated_at ?? 'none'}-${day.correction_count}-${day.error_count}`}
                            date={day.date}
                            correctionCount={day.correction_count}
                            errorCount={day.error_count}
                          />
                        ))}
                      </div>
                    )}
                  </section>
                </>
              )}
              </div>
            </div>

            <aside className="mt-5 min-w-0 lg:sticky lg:top-0 lg:mt-0">
              <div className="mb-1.5 flex items-baseline justify-between gap-2">
                <h2 className="text-[13px] font-semibold text-[#212529]">
                  {isWeek ? '历史周复盘' : '历史月复盘'}
                </h2>
                <span className="text-[11px] text-[#868e96]">按周期倒序</span>
              </div>
              <div className="rounded-2xl border border-[#dee2e6] bg-white p-3.5">
                {historyLoading ? (
                  <p className="py-4 text-center text-xs text-[#868e96]">
                    加载中…
                  </p>
                ) : historyError && historyItems.length === 0 ? (
                  <div className="py-3 text-center text-xs text-[#c92a2a]">
                    <p>{historyError}</p>
                    <button
                      type="button"
                      onClick={() => setHistoryVersion((value) => value + 1)}
                      className="mt-2 rounded-lg border border-[#ced4da] bg-white px-2.5 py-1 text-[11px] text-[#495057] hover:bg-[#f1f3f5]"
                    >
                      重试
                    </button>
                  </div>
                ) : historyItems.length === 0 ? (
                  <p className="py-4 text-center text-xs text-[#868e96]">
                    暂无历史复盘
                  </p>
                ) : (
                  <>
                    {historyGroups.map((group) => (
                      <div key={group.title}>
                        <div className="mb-0.5 mt-3 text-[11px] font-semibold text-[#868e96] first:mt-0">
                          {group.title}
                        </div>
                        {group.items.map((item) => (
                          <HistoryRow
                            key={item.period_start}
                            period={period}
                            item={item}
                            selected={item.period_start === selectedStart}
                            onSelect={() => selectHistoryItem(item)}
                          />
                        ))}
                      </div>
                    ))}
                    {historyError && (
                      <p className="mt-2 text-center text-[11px] text-[#c92a2a]">
                        {historyError}
                      </p>
                    )}
                    {historyHasMore && (
                      <div className="mt-2.5 text-center">
                        <button
                          type="button"
                          onClick={loadMoreHistory}
                          disabled={historyLoadingMore}
                          className="rounded-lg border border-[#ced4da] bg-white px-2.5 py-1 text-[11px] font-medium text-[#343a40] hover:bg-[#f1f3f5] disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40"
                        >
                          {historyLoadingMore ? '加载中…' : '加载更多'}
                        </button>
                      </div>
                    )}
                  </>
                )}
              </div>
              <p className="mt-2 text-[11px] leading-normal text-[#868e96]">
                当前周期高亮；点击任一项切换到该周期复盘。
              </p>
            </aside>
          </div>
        </div>
      </div>
    </div>
  )
}

function IssueBlock({
  issue,
  index,
}: {
  issue: PeriodReviewIssue
  index: number
}) {
  const [expanded, setExpanded] = useState(false)
  const examples = expanded ? issue.examples : issue.examples.slice(0, 2)

  return (
    <div className="mt-3 border-t border-[#f1f3f5] pt-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="grid size-5 shrink-0 place-items-center rounded-full bg-[#f1f3f5] text-[11px] text-[#495057]">
          {index + 1}
        </span>
        <span className="text-[13px] font-semibold text-[#212529]">
          {issue.title}
        </span>
        <span className="rounded bg-[#f3f0ff] px-1.5 py-0.5 text-[10px] text-[#5f3dc4]">
          {issue.type}
        </span>
      </div>
      <div className="mt-1.5 space-y-1.5">
        {examples.map((example, exampleIndex) => (
          <p
            key={`${example.source}-${example.fragment}-${exampleIndex}`}
            className="break-words rounded-r-md border-l-2 border-[#ced4da] bg-[#f8f9fa] px-2 py-1 text-xs text-[#495057]"
          >
            {example.source}
            {example.fragment && (
              <span className="ml-1.5 text-[#c92a2a] line-through">
                {example.fragment}
              </span>
            )}
            {example.fix && (
              <span className="ml-1 text-[#2b8a3e]">→ {example.fix}</span>
            )}
          </p>
        ))}
      </div>
      {issue.examples.length > 2 && (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="mt-1 text-xs text-[#0a7053] hover:underline"
        >
          {expanded ? '收起' : `展开其余 ${issue.examples.length - 2} 条`}
        </button>
      )}
      <p className="mt-1 text-xs text-[#868e96]">{issue.advice}</p>
    </div>
  )
}

function CandidateCard({
  issue,
  actingKey,
  onAct,
}: {
  issue: PeriodReviewIssue
  actingKey: string | null
  onAct: (action: 'record' | 'ignore') => void
}) {
  const recorded = isRecorded(issue)
  const ignored = isIgnored(issue)
  const busy = actingKey?.startsWith(`${issue.pattern_key}:`) ?? false
  const locked = actingKey !== null && !busy
  const recordBusy = actingKey === `${issue.pattern_key}:record`
  const ignoreBusy = actingKey === `${issue.pattern_key}:ignore`

  let statusLabel: string | null = null
  let statusClass = ''
  if (recorded) {
    statusLabel = '✓ 已记录'
    statusClass = 'bg-[#e6fcf5] text-[#0a7053]'
  } else if (ignored) {
    statusLabel = '已忽略'
    statusClass = 'bg-[#f1f3f5] text-[#868e96]'
  } else if (issue.knowledge_exists) {
    statusLabel = '已在知识库 · 记录以补充例句'
    statusClass = 'bg-[#e6fcf5] text-[#0a7053]'
  } else {
    statusLabel = '新知识点'
    statusClass = 'bg-[#f3f0ff] text-[#5f3dc4]'
  }

  return (
    <div
      className={`rounded-[10px] border border-[#dee2e6] p-3 transition-opacity ${
        locked ? 'opacity-60' : ''
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <p className="min-w-0 break-words text-[13px] font-semibold text-[#212529]">
          {issue.title}
        </p>
        <span
          className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${statusClass}`}
        >
          {statusLabel}
        </span>
      </div>
      <p className="mb-2 mt-1.5 text-xs leading-relaxed text-[#495057]">
        {issue.rule}
      </p>
      {issue.examples.length > 0 && (
        <ul className="space-y-1">
          {issue.examples.slice(0, 2).map((example, index) => (
            <li
              key={`${issue.pattern_key}-${example.source}-${index}`}
              className="break-words rounded-md bg-[#f8f9fa] px-2 py-1 text-xs text-[#495057]"
            >
              {example.source}
              {example.fragment && (
                <span className="ml-1.5 text-[#c92a2a] line-through">
                  {example.fragment}
                </span>
              )}
              {example.fix && (
                <span className="ml-1 text-[#2b8a3e]">→ {example.fix}</span>
              )}
            </li>
          ))}
        </ul>
      )}
      <div className="mt-2 flex flex-wrap items-center gap-2.5">
        {!recorded && !ignored && (
          <>
            <Button
              onClick={() => onAct('record')}
              disabled={busy || locked}
              className="h-7 bg-[#0ca678] px-2.5 text-[11px] text-white hover:bg-[#12c493] disabled:bg-[#99f0d8]"
            >
              {recordBusy ? '记录中…' : '记录错误'}
            </Button>
            <button
              type="button"
              onClick={() => onAct('ignore')}
              disabled={busy || locked}
              className="text-xs text-[#868e96] hover:text-[#495057] disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40"
            >
              {ignoreBusy ? '忽略中…' : '忽略'}
            </button>
          </>
        )}
      </div>
    </div>
  )
}

function DayRecordRow({
  date,
  correctionCount,
  errorCount,
}: {
  date: string
  correctionCount: number
  errorCount: number
}) {
  const [expanded, setExpanded] = useState(false)
  const [records, setRecords] = useState<StoredCorrection[] | null>(null)
  const [nextCursor, setNextCursor] = useState<string | null>(null)
  const [hasMore, setHasMore] = useState(false)
  const [loading, setLoading] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [loadMoreError, setLoadMoreError] = useState<string | null>(null)
  const requestRef = useRef(0)

  async function loadRecords() {
    const requestId = ++requestRef.current
    setLoading(true)
    setError(null)
    setLoadMoreError(null)
    try {
      const { from, to } = dayBounds(date)
      const page = await fetchCorrectionsPage(from, to, { limit: 100 })
      if (requestRef.current === requestId) {
        setRecords(page.corrections)
        setNextCursor(page.next_cursor)
        setHasMore(page.has_more)
      }
    } catch (err) {
      if (requestRef.current === requestId) {
        setError(err instanceof Error ? err.message : '加载失败，请重试')
      }
    } finally {
      if (requestRef.current === requestId) {
        setLoading(false)
      }
    }
  }

  async function loadMoreRecords() {
    if (loading || loadingMore || !hasMore || !nextCursor) return
    const requestId = requestRef.current
    setLoadingMore(true)
    setLoadMoreError(null)
    try {
      const { from, to } = dayBounds(date)
      const page = await fetchCorrectionsPage(from, to, {
        limit: 100,
        before: nextCursor,
      })
      if (requestRef.current !== requestId) return
      setRecords((prev) => {
        const base = prev ?? []
        const seen = new Set(base.map((item) => item.id))
        return [
          ...base,
          ...page.corrections.filter((item) => !seen.has(item.id)),
        ]
      })
      setNextCursor(page.next_cursor)
      setHasMore(page.has_more)
    } catch (err) {
      if (requestRef.current === requestId) {
        setLoadMoreError(
          err instanceof Error ? err.message : '加载更多失败，请重试',
        )
      }
    } finally {
      if (requestRef.current === requestId) {
        setLoadingMore(false)
      }
    }
  }

  function toggle() {
    const next = !expanded
    setExpanded(next)
    if (next && records === null && !loading) {
      void loadRecords()
    }
  }

  return (
    <div>
      <button
        type="button"
        onClick={toggle}
        aria-expanded={expanded}
        className="flex w-full items-center justify-between gap-3 border-t border-[#f1f3f5] py-2.5 text-left text-xs text-[#495057] first:border-t-0 hover:bg-[#f8f9fa] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40"
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="w-3 shrink-0 text-[#adb5bd]" aria-hidden="true">
            {expanded ? '▾' : '▸'}
          </span>
          <span className="truncate">{formatDayShort(date)}</span>
        </span>
        <span className="shrink-0 text-[#868e96]">
          {correctionCount} 条 · {errorCount} 个错误
        </span>
      </button>
      {expanded && (
        <div className="border-t border-[#f1f3f5] py-2.5">
          {loading && records === null ? (
            <p className="py-3 text-center text-xs text-[#868e96]">
              加载中…
            </p>
          ) : error && records === null ? (
            <div className="py-2 text-center text-xs text-[#c92a2a]">
              <p>{error}</p>
              <button
                type="button"
                onClick={() => void loadRecords()}
                className="mt-2 rounded-lg border border-[#ced4da] bg-white px-2.5 py-1 text-[11px] text-[#495057] hover:bg-[#f1f3f5]"
              >
                重试
              </button>
            </div>
          ) : records && records.length > 0 ? (
            <>
              <p className="mb-2 text-right text-[11px] text-[#868e96]">
                已加载 {records.length}/{correctionCount} 条
              </p>
              <div className="space-y-2.5">
                {records.map((record) => (
                  <RecordCard key={record.id} record={record} />
                ))}
              </div>
              {loadMoreError && (
                <p className="mt-2 text-center text-[11px] text-[#c92a2a]">
                  {loadMoreError}
                </p>
              )}
              {hasMore && (
                <div className="mt-3 text-center">
                  <button
                    type="button"
                    onClick={() => void loadMoreRecords()}
                    disabled={loadingMore}
                    className="rounded-lg border border-[#ced4da] bg-white px-2.5 py-1 text-[11px] font-medium text-[#343a40] hover:bg-[#f1f3f5] disabled:cursor-not-allowed disabled:opacity-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40"
                  >
                    {loadingMore ? '加载中…' : '加载更多'}
                  </button>
                </div>
              )}
            </>
          ) : (
            <p className="py-2 text-center text-xs text-[#868e96]">
              当天没有纠错记录。
            </p>
          )}
        </div>
      )}
    </div>
  )
}

function HistoryRow({
  period,
  item,
  selected,
  onSelect,
}: {
  period: ReviewPeriod
  item: PeriodHistoryItem
  selected: boolean
  onSelect: () => void
}) {
  const rangeLabel =
    period === 'week'
      ? formatWeekRange(item.period_start, item.period_end)
      : formatMonthTitle(item.period_start)
  const percent =
    item.candidate_total > 0
      ? Math.round((item.sedimented / item.candidate_total) * 100)
      : 0

  return (
    <button
      type="button"
      onClick={onSelect}
      aria-current={selected ? 'true' : undefined}
      data-testid={`history-item-${item.period_start}`}
      data-period-start={item.period_start}
      className={`flex w-full items-center gap-2 rounded-lg border-b border-[#f1f3f5] px-2 py-2 text-left text-[11px] transition-colors last:border-b-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#0ca678]/40 ${
        selected
          ? 'bg-[#f0fdfa] ring-1 ring-inset ring-[#b2f2e5]'
          : 'hover:bg-[#f8f9fa]'
      }`}
    >
      <span className="min-w-0 flex-1">
        <span className="block text-xs font-medium text-[#212529]">
          {rangeLabel}
        </span>
        <span className="mt-0.5 block text-[10px] text-[#868e96]">
          {item.correction_count} 次 · {item.error_count} 错
        </span>
        <span className="mt-0.5 flex items-center gap-1.5 text-[10px] text-[#868e96]">
          <span className="whitespace-nowrap">
            已沉淀 {item.sedimented}/{item.candidate_total}
          </span>
          <span className="block h-1 w-14 overflow-hidden rounded-full bg-[#f1f3f5]">
            <span
              className="block h-full rounded-full bg-[#0ca678]"
              style={{ width: `${percent}%` }}
            />
          </span>
        </span>
      </span>
      <StatusBadge status={item.status} compact />
      <span className="shrink-0 text-[#adb5bd]" aria-hidden="true">
        ›
      </span>
    </button>
  )
}

function RecordCard({ record }: { record: StoredCorrection }) {
  const report = normalizeStoredReport(record.report)
  return (
    <div className="rounded-xl border border-[#dee2e6] bg-white p-3">
      <p className="break-words text-sm font-semibold text-[#212529]">
        {record.source_text}
      </p>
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
                  <span
                    className={`rounded px-1.5 py-0.5 text-xs ${severityClass(error.severity)}`}
                  >
                    {error.severity}
                  </span>
                  <span className="rounded bg-[#f1f3f5] px-1.5 py-0.5 text-xs text-[#495057]">
                    {error.type}
                  </span>
                  <span className="break-words text-sm font-medium text-[#c92a2a] line-through">
                    {error.fragment}
                  </span>
                </div>
                <p className="mt-1 text-xs text-[#495057]">{error.reason}</p>
                <p className="mt-0.5 text-xs font-medium text-[#2b8a3e]">
                  ✅ {error.fix}
                </p>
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
            <div
              key={key}
              className="rounded-lg border border-dashed border-[#0ca678] bg-[#f0fdfa] p-2.5"
            >
              <p className={`text-xs font-semibold ${meta.color}`}>
                {meta.label}
              </p>
              <p className="mt-1 whitespace-pre-wrap break-words text-xs text-[#212529]">
                {rewrite.text}
              </p>
              {rewrite.note && (
                <p className="mt-1 text-xs text-[#868e96]">{rewrite.note}</p>
              )}
            </div>
          )
        })}
      </div>
    </div>
  )
}
