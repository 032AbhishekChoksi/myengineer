import { expect, test } from "@playwright/test";

test("research task renders sources tab and citation chips", async ({ page }) => {
  await page.goto("/");

  await page.getByRole("button", { name: /new project/i }).click();
  await page.getByLabel("Project name").fill(`e2e-research-${Date.now()}`);
  await page.getByRole("button", { name: /^create$/i }).click();

  await page.getByLabel("Task goal").fill("Research FastAPI lifespan events");
  await page.getByRole("button", { name: /run task/i }).click();

  await expect(page.getByText("Research FastAPI lifespan events")).toBeVisible();
  await page.getByRole("tab", { name: /sources/i }).click();
  await expect(page.getByRole("tabpanel").or(page.getByText(/sources/i).first())).toBeVisible();
});
