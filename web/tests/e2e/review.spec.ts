import { expect, test } from '@playwright/test'

import { login } from './auth'

test.beforeEach(async ({ page }) => {
  await login(page)
})

test('R-01 复盘页展示当天记录并可生成总结', async ({ page }) => {
  await page.goto('/correction/stream')
  await page
    .getByPlaceholder('输入英文，获取纠错和改写')
    .fill('Yesterday I go to school today.')
  await page.getByRole('button', { name: '发送', exact: true }).click()
  await expect(page.getByTestId('correction-timing').last()).toContainText('总耗时')

  await page.goto('/review')
  await expect(page.getByText('Yesterday I go to school today.').first()).toBeVisible()

  const generate = page.getByRole('button', { name: /生成今日复盘|重新生成/ }).first()
  await generate.click()
  await expect(page.getByText('今日总结')).toBeVisible()
  await expect(page.getByText('模拟知识点').first()).toBeVisible()
  await expect(page.getByText('今天识别到的知识点')).toBeVisible()
})

test('R-02 已生成的复盘刷新后直接读取缓存', async ({ page }) => {
  await page.goto('/review')
  const generate = page.getByRole('button', { name: /生成今日复盘|重新生成/ }).first()
  await generate.click()
  await expect(page.getByText('今日总结')).toBeVisible()

  await page.reload()
  await expect(page.getByText('今日总结')).toBeVisible()
  await expect(page.getByText('今天识别到的知识点')).toBeVisible()
})
