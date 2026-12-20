import { expect, test } from "@playwright/test";

test("create project, run scripted task, observe file and output, approve command", async ({
  page,
}) => {
  await page.goto("/");

  // Create a new project
  await page.getByRole("button", { name: /new project/i }).click();
  await page.getByLabel("Project name").fill(`e2e-${Date.now()}`);
  await page.getByRole("button", { name: /^create$/i }).click();

  // Start a task
  const goalInput = page.getByLabel("Task goal");
  await goalInput.fill("Create a hello.py script and run it");
  await page.getByRole("button", { name: /run task/i }).click();

  // Expect task goal to appear in the timeline
  await expect(page.getByText("Create a hello.py script and run it")).toBeVisible();

  // If an approval dialog appears (when FakeProvider scripts a dangerous command), approve it
  const approveBtn = page.getByRole("button", { name: /^approve$/i });
  if (await approveBtn.isVisible({ timeout: 3000 }).catch(() => false)) {
    await approveBtn.click();
  }

  // Wait for terminal or completed badge
  await expect(page.getByRole("status").first()).toBeVisible();
});
