import { expect, test } from '@playwright/test'

import { login } from './auth'

test.beforeEach(async ({ page }) => {
  await login(page)
})

async function submitUniqueSentence(page: Parameters<typeof login>[0]) {
  const marker = `Knowledge test ${Date.now()}`
  await page.goto('/correction/stream')
  await page
    .getByPlaceholder('输入英文，获取纠错和改写')
    .fill(`Yesterday I go to ${marker}.`)
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.getByTestId('correction-timing').last()).toContainText('总耗时')
}

async function ensureReview(page: Parameters<typeof login>[0]) {
  await page.goto('/review')
  const trigger = page
    .getByRole('button', { name: /生成今日复盘|重新生成/ })
    .first()
  await expect(trigger).toBeVisible()
  await trigger.click()
  await expect(page.getByText('今日总结')).toBeVisible()
}

test('K-01 记录后进入详情，展示规则与错题例句', async ({ page }) => {
  await submitUniqueSentence(page)
  await ensureReview(page)

  await page.getByRole('button', { name: '记录错误' }).first().click()
  await expect(page.getByText('✓ 已记录').first()).toBeVisible()

  await page.goto('/knowledge')
  const card = page.getByRole('button').filter({ hasText: '模拟知识点' }).first()
  await expect(card).toBeVisible()
  await expect(card).toContainText('错误记录')

  await card.click()
  await expect(page).toHaveURL(/id=/)
  await expect(page.getByRole('heading', { name: '模拟知识点' })).toBeVisible()
  await expect(page.getByText(/错误记录\s*\d+\s*条/).first()).toBeVisible()
  await expect(page.locator('[data-testid="knowledge-instance"]').first()).toBeVisible()

  // 直接打开 / 刷新详情仍可用
  await page.reload()
  await expect(page.getByRole('heading', { name: '模拟知识点' })).toBeVisible()
  await expect(page.locator('[data-testid="knowledge-instance"]').first()).toBeVisible()

  // 若已有带 AI 示范的卡片，验证区块渲染（历史数据可能没有）
  const token = await page.evaluate(() => localStorage.getItem('echo_token'))
  const response = await page.request.get(
    'http://localhost:8000/api/v1/knowledge-points?limit=100',
    { headers: { Authorization: `Bearer ${token}` } },
  )
  const items = (await response.json()).items as Array<{
    id: string
    example: unknown
  }>
  const withExample = items.find((item) => item.example)
  if (withExample) {
    await page.goto(`/knowledge?id=${withExample.id}`)
    await expect(page.getByText('AI 示范')).toBeVisible()
  }

  await page.getByRole('button', { name: /返回列表/ }).click()
  await expect(page).not.toHaveURL(/id=/)
  await expect(page.getByRole('heading', { name: '知识库' })).toBeVisible()
})

test('K-03 浏览器返回键从详情回到列表', async ({ page }) => {
  await page.goto('/knowledge')
  await page.getByRole('button').filter({ hasText: '模拟知识点' }).first().click()
  await expect(page).toHaveURL(/id=/)
  await page.goBack()
  await expect(page).not.toHaveURL(/id=/)
  await expect(page.getByRole('heading', { name: '知识库' })).toBeVisible()
})

test('K-02 重复记录同一句不增加错误记录数', async ({ page }) => {
  await submitUniqueSentence(page)
  await ensureReview(page)
  await page.getByRole('button', { name: '记录错误' }).first().click()
  await expect(page.getByText('✓ 已记录').first()).toBeVisible()

  await page.goto('/knowledge')
  const before = await page
    .getByRole('button')
    .filter({ hasText: '模拟知识点' })
    .first()
    .innerText()
  const beforeCount = Number(before.match(/错误记录\s*(\d+)\s*条/)?.[1] ?? '0')

  await ensureReview(page)
  await page.getByRole('button', { name: '记录错误' }).first().click()
  await expect(page.getByText('✓ 已记录').first()).toBeVisible()

  await page.goto('/knowledge')
  const after = await page
    .getByRole('button')
    .filter({ hasText: '模拟知识点' })
    .first()
    .innerText()
  const afterCount = Number(after.match(/错误记录\s*(\d+)\s*条/)?.[1] ?? '0')

  expect(afterCount).toBe(beforeCount)
})
