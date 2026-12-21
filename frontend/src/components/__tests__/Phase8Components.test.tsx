import { describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import axe from "axe-core";
import { CommandPalette } from "../CommandPalette";
import { LoginPage } from "../../pages/LoginPage";
import { OnboardingWizard } from "../OnboardingWizard";

async function assertNoSeriousA11yViolations(container: HTMLElement) {
  const results = await axe.run(container);
  const serious = results.violations.filter(
    (v) => v.impact === "serious" || v.impact === "critical"
  );
  expect(serious).toEqual([]);
}

describe("Phase 8 UI & Accessibility", () => {
  it("CommandPalette filters and triggers actions with zero a11y violations", async () => {
    const onSelect = vi.fn();
    const onClose = vi.fn();
    const { container } = render(
      <CommandPalette
        open={true}
        onClose={onClose}
        items={[
          { id: "1", label: "Open Settings", onSelect },
          { id: "2", label: "Open Admin Console", onSelect: vi.fn() },
        ]}
      />
    );
    await assertNoSeriousA11yViolations(container);

    const input = screen.getByLabelText("Search commands");
    fireEvent.change(input, { target: { value: "Settings" } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("LoginPage renders accessible form", async () => {
    const { container } = render(<LoginPage />);
    expect(screen.getByLabelText("Email")).toBeInTheDocument();
    expect(screen.getByLabelText("Password")).toBeInTheDocument();
    await assertNoSeriousA11yViolations(container);
  });

  it("OnboardingWizard renders accessible steps", async () => {
    const { container } = render(<OnboardingWizard onComplete={vi.fn()} />);
    expect(screen.getByText(/Welcome to MyEngineer/i)).toBeInTheDocument();
    await assertNoSeriousA11yViolations(container);
  });
});
