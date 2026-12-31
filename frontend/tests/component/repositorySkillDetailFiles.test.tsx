// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { App, ConfigProvider } from "antd";
import JSZip from "jszip";
import { expect, test, vi } from "vitest";
import RepositorySkillDetail from "@/app/resource-space/skill/components/RepositorySkillDetail";
import { RepositoryPresentationContext } from "@/hooks/useRepositoryPresentation";
import type { SkillRepositoryListingDetail } from "@/types/skillRepository";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: { count?: number }) =>
      key === "skillRepository.detail.agentReferenceCount"
        ? `${options?.count} agents`
        : key,
  }),
}));
vi.mock("@/components/common/markdownRenderer", () => ({
  MarkdownRenderer: ({ content }: { content: string }) => <div>{content}</div>,
}));
vi.mock("@/lib/logger", () => ({ default: { error: vi.fn() } }));
vi.mock("@/components/providers/AuthorizationProvider", () => ({
  useAuthorizationContext: () => ({ user: { authProvider: undefined } }),
}));

function show(
  detail: Partial<SkillRepositoryListingDetail>,
  options: {
    onInstall?: () => void;
    onClose?: () => void;
    installed?: boolean;
  } = {}
) {
  render(
    <ConfigProvider theme={{ token: { motion: false } }}>
      <App>
        <RepositoryPresentationContext.Provider
          value={{ layout: "cards", resourceType: "skill" }}
        >
          <RepositorySkillDetail
            open
            detail={{
              skill_repository_id: 1,
              name: "Example",
              status: "shared",
              ...detail,
            }}
            isLoading={false}
            isError={false}
            isFetching={false}
            onClose={vi.fn()}
            onRetry={vi.fn()}
            {...options}
          />
        </RepositoryPresentationContext.Provider>
      </App>
    </ConfigProvider>
  );
  expect(document.querySelector(".ant-drawer-right")).not.toBeNull();
  expect(document.querySelector(".ant-modal")).toBeNull();
}

test.each([
  [11, "11 agents"],
  [0, "0 agents"],
  [undefined, "resourceCenter.notRecorded"],
])("displays the agent reference count %s", (count, expected) => {
  show({ agent_reference_count: count });
  const row = screen.getByText(
    "skillRepository.detail.referencedBy"
  ).parentElement!;
  expect(within(row).getByText(expected)).toBeVisible();
});

test("reads the frozen ZIP and removes its common root folder", async () => {
  const zip = new JSZip();
  zip.file("example/SKILL.md", "Frozen skill content");
  zip.file("example/manual.pdf", new Uint8Array([0, 1, 2]));
  show({ skill_zip_base64: await zip.generateAsync({ type: "base64" }) });
  expect(await screen.findByText("Frozen skill content")).toBeVisible();
  expect(screen.getByText("manual.pdf")).toBeVisible();
  expect(screen.queryByText("example/SKILL.md")).not.toBeInTheDocument();
});

test("opens the entry source with line numbers and browses the published folders", async () => {
  const zip = new JSZip();
  const source = "---\r\nversion: v1.0.0\r\n---\r\n# Example\r\n";
  zip.file("Example/reference/reference.md", "Reference text");
  zip.file("Example/SKILL.md", source);
  const onInstall = vi.fn();
  const onClose = vi.fn();
  const archive = await zip.generateAsync({ type: "base64" });
  show(
    {
      source: "official",
      skill_zip_base64: archive,
    },
    { onInstall, onClose }
  );

  expect(screen.getByText("skillRepository.detail.official")).toBeVisible();
  expect(
    await screen.findByText("skillRepository.detail.entryFile")
  ).toBeVisible();
  expect(
    screen.queryByText("resourceCenter.publishedVersion")
  ).not.toBeInTheDocument();
  expect(screen.getByText(/version: v1\.0\.0/)).toBeVisible();
  expect(screen.getByText("1 2 3 4")).toHaveAttribute("aria-hidden", "true");
  await waitFor(() => {
    expect(
      screen.getByText("reference.md").closest(".ant-tree-treenode-motion")
    ).toBeNull();
  });
  fireEvent.click(screen.getByText("reference.md"));
  expect(await screen.findByText("Reference text")).toBeVisible();
  const footer = within(screen.getByRole("contentinfo"));
  const install = footer.getByRole("button", {
    name: "resourceCenter.install",
  });
  expect(footer.getAllByRole("button")).toHaveLength(1);
  expect(
    screen
      .getByRole("button", {
        name: "skillRepository.detail.exportZip",
      })
      .closest("header")
  ).toBeTruthy();
  expect(
    footer.queryByRole("button", { name: "common.close" })
  ).not.toBeInTheDocument();
  expect(install).toBeEnabled();
  fireEvent.click(install);
  expect(onInstall).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "common.close" }));
  expect(onClose).toHaveBeenCalledOnce();
});

test("uses snapshot content when the archive is absent", async () => {
  show(
    { skill_info_json: { content: "Snapshot content" } },
    { onInstall: vi.fn() }
  );
  await waitFor(() =>
    expect(screen.getByText("Snapshot content")).toBeVisible()
  );
  expect(
    screen.getByRole("button", { name: "resourceCenter.install" })
  ).toBeDisabled();
  expect(
    screen.getByRole("button", { name: "skillRepository.detail.exportZip" })
  ).toBeEnabled();
});

test.each(["published archive", "legacy snapshot"] as const)(
  "exports a %s without installing the skill",
  async (source) => {
    const zip = new JSZip();
    zip.file("Example/SKILL.md", "Published guide");
    zip.file("Example/assets/sample.bin", new Uint8Array([0, 255]));
    const createObjectURL = vi.fn((_archive: Blob) => "blob:test-skill");
    const revokeObjectURL = vi.fn();
    vi.stubGlobal(
      "URL",
      class extends URL {
        static createObjectURL = createObjectURL;
        static revokeObjectURL = revokeObjectURL;
      }
    );
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        expect(this.download).toBe("Example.zip");
      });
    try {
      const onInstall = vi.fn();
      const archive = await zip.generateAsync({ type: "base64" });
      show(
        source === "published archive"
          ? { skill_zip_base64: archive }
          : { skill_info_json: { content: "Frozen snapshot" } },
        { onInstall }
      );
      const button = screen.getByRole("button", {
        name: "skillRepository.detail.exportZip",
      });
      await waitFor(() => expect(button).toBeEnabled());
      fireEvent.click(button);
      await waitFor(() =>
        expect(revokeObjectURL).toHaveBeenCalledWith("blob:test-skill")
      );
      expect(click).toHaveBeenCalledOnce();
      const [blob] = createObjectURL.mock.calls[0];
      const reader = new FileReader();
      const bytes = await new Promise<ArrayBuffer>((resolve, reject) => {
        reader.onload = () => resolve(reader.result as ArrayBuffer);
        reader.onerror = reject;
        reader.readAsArrayBuffer(blob);
      });
      const exported = await JSZip.loadAsync(bytes);
      const guide = await exported.file("Example/SKILL.md")?.async("string");
      if (source === "published archive") {
        expect(guide).toBe("Published guide");
        expect(
          await exported.file("Example/assets/sample.bin")?.async("uint8array")
        ).toEqual(new Uint8Array([0, 255]));
      } else {
        expect(guide).toContain('name: "Example"');
        expect(guide).toContain("Frozen snapshot");
        expect(
          Object.values(exported.files).filter((entry) => !entry.dir)
        ).toHaveLength(1);
      }
      expect(onInstall).not.toHaveBeenCalled();
    } finally {
      click.mockRestore();
      vi.unstubAllGlobals();
    }
  }
);

test("labels an installed skill and disables reinstalling it", async () => {
  const zip = new JSZip();
  zip.file("SKILL.md", "Installed skill content");
  const onInstall = vi.fn();
  show(
    { skill_zip_base64: await zip.generateAsync({ type: "base64" }) },
    { onInstall, installed: true }
  );
  expect(await screen.findByText("Installed skill content")).toBeVisible();
  const button = screen.getByRole("button", {
    name: "resourceCenter.installed",
  });
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(onInstall).not.toHaveBeenCalled();
});

test("reports corrupt archives while retaining the skill metadata", async () => {
  show({ skill_zip_base64: "invalid-archive" });
  await waitFor(() =>
    expect(
      screen.getByText("skillManagement.detail.fileReadFailed")
    ).toBeVisible()
  );
  expect(screen.getByText("Example")).toBeVisible();
});
