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

test('K-01 记录错误后知识库出现卡片并可查看实例', async ({ page }) => {
  await submitUniqueSentence(page)
  await ensureReview(page)

  await page.getByRole('button', { name: '记录错误' }).first().click()
  await expect(page.getByText('✓ 已记录').first()).toBeVisible()

  await page.goto('/knowledge')
  await expect(page.getByText('模拟知识点').first()).toBeVisible()
  await page.getByText('模拟知识点').first().click()
  await page.getByRole('button', { name: '查看错误列表' }).click()
  await expect(page.locator('[data-testid="knowledge-instance"]').first()).toBeVisible()
})

test('K-02 重复记录同一句不增加例句数', async ({ page }) => {
  await submitUniqueSentence(page)
  await ensureReview(page)
  await page.getByRole('button', { name: '记录错误' }).first().click()
  await expect(page.getByText('✓ 已记录').first()).toBeVisible()

  await page.goto('/knowledge')
  await page.getByText('模拟知识点').first().click()
  const summary = page.getByText(/共 \d+ 条句子犯过，\d+ 条例句/)
  const before = await summary.innerText()
  const beforeInstances = Number(before.match(/，(\d+) 条例句/)?.[1] ?? '0')

  await ensureReview(page)
  await page.getByRole('button', { name: '记录错误' }).first().click()
  await expect(page.getByText('✓ 已记录').first()).toBeVisible()

  await page.goto('/knowledge')
  await page.getByText('模拟知识点').first().click()
  const after = await page.getByText(/共 \d+ 条句子犯过，\d+ 条例句/).innerText()
  const afterInstances = Number(after.match(/，(\d+) 条例句/)?.[1] ?? '0')

  expect(afterInstances).toBe(beforeInstances)
})
