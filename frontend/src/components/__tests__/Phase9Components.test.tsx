import { describe, expect, it, vi } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import axe from "axe-core";
import { GitPanel } from "../GitPanel";
import { DeployPanel } from "../DeployPanel";

describe("Phase 9 Git & Deploy UI", () => {
  it("GitPanel runs pre-push check and displays high-risk warning", async () => {
    const onPublishCheck = vi.fn().mockResolvedValue({
      ok: true,
      high_risk_paths: [".github/workflows/ci.yml"],
    });
    const { container } = render(
      <GitPanel projectId="p1" onPublishCheck={onPublishCheck} />
    );
    fireEvent.click(screen.getByRole("button", { name: /Run Pre-Push Check/i }));
    await waitFor(() => {
      expect(screen.getByText(/High-risk paths modified/i)).toBeInTheDocument();
    });
    const results = await axe.run(container);
    expect(results.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });

  it("DeployPanel deploys preview and renders status", async () => {
    const onDeploy = vi.fn().mockResolvedValue({
      url: "https://dep-1.preview.local",
      status: "ready",
    });
    const { container } = render(<DeployPanel projectId="p1" onDeploy={onDeploy} />);
    fireEvent.click(screen.getByRole("button", { name: /Deploy/i }));
    await waitFor(() => {
      expect(screen.getByText(/https:\/\/dep-1\.preview\.local/)).toBeInTheDocument();
    });
    const results = await axe.run(container);
    expect(results.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
});
