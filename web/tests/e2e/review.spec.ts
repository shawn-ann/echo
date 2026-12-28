import { expect, test, type Page } from '@playwright/test'

import { login } from './auth'

const COMPOSER = '输入英文，获取纠错和改写'
const OVERVIEW = '本周期主要问题是时态和冠词。'
const STALE_BANNER = '本周有新增纠错，当前总结可能已过期。'

test.beforeEach(async ({ page }) => {
  await login(page)
})

async function submitCorrection(page: Page, prefix: string) {
  const marker = `${prefix} ${Date.now()}`
  await page.goto('/correction/stream')
  await page
    .getByPlaceholder(COMPOSER)
    .fill(`Yesterday I go to ${marker}.`)
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.getByTestId('correction-timing').last()).toContainText(
    '总耗时',
  )
}

async function ensureWeekReview(page: Page) {
  await page.goto('/review')
  await expect(page.getByRole('tab', { name: '周复盘' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  const generate = page.getByRole('button', { name: '生成本周复盘' })
  const regenerate = page.getByRole('button', { name: '重新生成' }).first()
  await expect(generate.or(regenerate)).toBeVisible()
  if (await generate.isVisible()) {
    await generate.click()
  } else {
    page.once('dialog', (dialog) => dialog.accept())
    await regenerate.click()
  }
  await expect(page.getByRole('heading', { name: '本周复盘' })).toBeVisible()
  await expect(page.getByText(OVERVIEW)).toBeVisible()
}

test('R-01 本周可生成并展示复盘与候选', async ({ page }) => {
  await submitCorrection(page, 'Review R01')
  await ensureWeekReview(page)

  await expect(page.getByRole('heading', { name: '本周复盘' })).toBeVisible()
  await expect(page.getByText('模拟知识点').first()).toBeVisible()
  await expect(page.getByText(/已沉淀 \d+\/\d+/).first()).toBeVisible()
  await expect(
    page.getByRole('heading', { name: '本周纠错记录' }),
  ).toBeVisible()
})

test('R-02 刷新命中缓存', async ({ page }) => {
  await submitCorrection(page, 'Review R02')
  await page.goto('/review')
  const generate = page.getByRole('button', { name: '生成本周复盘' })
  const heading = page.getByRole('heading', { name: '本周复盘' })
  await expect(generate.or(heading)).toBeVisible()
  if (await generate.isVisible()) {
    await generate.click()
  }
  await expect(heading).toBeVisible()

  await page.reload()
  await expect(heading).toBeVisible()
  await expect(page.getByText(/生成于/)).toBeVisible()
})

test('R-03 新增纠错后标记有新增并可重新生成', async ({ page }) => {
  await submitCorrection(page, 'Review R03 base')
  await ensureWeekReview(page)

  await submitCorrection(page, 'Review R03 extra')
  await page.goto('/review')

  await expect(page.getByText(STALE_BANNER)).toBeVisible()
  await expect(page.getByTestId('period-status')).toContainText('有新增')

  page.once('dialog', (dialog) => dialog.accept())
  await page.getByRole('button', { name: '重新生成' }).first().click()

  await expect(page.getByText(STALE_BANNER)).toHaveCount(0)
  await expect(page.getByTestId('period-status')).toContainText('已复盘')
})

test('R-04 月复盘独立于周复盘', async ({ page }) => {
  await submitCorrection(page, 'Review R04')
  await ensureWeekReview(page)
  const weekTitle = await page.getByTestId('period-title').innerText()

  await page.getByRole('tab', { name: '月复盘' }).click()
  await expect(page.getByRole('tab', { name: '月复盘' })).toHaveAttribute(
    'aria-selected',
    'true',
  )
  await expect(page.getByRole('heading', { name: '本月复盘' })).toBeVisible()
  await expect(
    page.getByRole('heading', { name: '历史月复盘' }),
  ).toBeVisible()

  const generateMonth = page.getByRole('button', { name: '生成本月复盘' })
  const regenerateMonth = page.getByRole('button', { name: '重新生成' }).first()
  await expect(generateMonth.or(regenerateMonth)).toBeVisible()
  if (await generateMonth.isVisible()) {
    await expect(page.getByText(OVERVIEW)).toHaveCount(0)
    await generateMonth.click()
  } else {
    page.once('dialog', (dialog) => dialog.accept())
    await regenerateMonth.click()
  }
  await expect(page.getByRole('heading', { name: '本月复盘' })).toBeVisible()
  await expect(page.getByText(OVERVIEW)).toBeVisible()

  await page.getByRole('tab', { name: '周复盘' }).click()
  await expect(page.getByRole('heading', { name: '本周复盘' })).toBeVisible()
  await expect(page.getByTestId('period-title')).toHaveText(weekTitle)
  await expect(page.getByText(OVERVIEW)).toBeVisible()
})

test('R-05 历史列表可切换周期', async ({ page }) => {
  await submitCorrection(page, 'Review R05')
  await ensureWeekReview(page)

  const currentRow = page.locator(
    '[data-testid^="history-item-"][aria-current="true"]',
  )
  await expect(currentRow).toHaveCount(1)
  const currentStart = await currentRow.getAttribute('data-period-start')
  expect(currentStart).toBeTruthy()
  const weekTitle = await page.getByTestId('period-title').innerText()

  await page.getByRole('button', { name: '上一周' }).click()
  await expect(page.getByTestId('period-title')).not.toHaveText(weekTitle)
  await expect(page.getByTestId('period-status')).toContainText(
    /未复盘|无纠错/,
  )

  const historyRow = page.getByTestId(`history-item-${currentStart}`)
  await expect(historyRow).toBeVisible()
  await historyRow.click()
  await expect(page.getByTestId('period-title')).toHaveText(weekTitle)
  await expect(page.getByRole('heading', { name: '本周复盘' })).toBeVisible()
  await expect(historyRow).toHaveAttribute('aria-current', 'true')
})
