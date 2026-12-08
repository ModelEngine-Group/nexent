// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { act, renderHook } from "@testing-library/react";
import { expect, test } from "vitest";
import {
  parseFilePreviewDisabled,
  useFilePreviewDisabled,
} from "@/hooks/useFilePreviewDisabled";
import { useGlobalConfigStore } from "@/stores/global";

test.each([
  ["boolean true", true],
  ["lowercase string", "true"],
  ["uppercase string", "TRUE"],
  ["mixed case with spaces", "  True "],
])("parseFilePreviewDisabled enables the switch for %s", (_label, value) => {
  expect(parseFilePreviewDisabled(value)).toBe(true);
});

test.each([
  ["boolean false", false],
  ["undefined", undefined],
  ["null", null],
  ["empty string", ""],
  ["the word false", "false"],
  ["the digit one", "1"],
  ["yes", "yes"],
  ["a number", 1],
])("parseFilePreviewDisabled keeps the switch off for %s", (_label, value) => {
  expect(parseFilePreviewDisabled(value)).toBe(false);
});

test("useFilePreviewDisabled is off before the configuration is loaded", () => {
  useGlobalConfigStore.setState({ config: {} });
  const { result } = renderHook(useFilePreviewDisabled);
  expect(result.current).toBe(false);
});

test("useFilePreviewDisabled follows the stored configuration", () => {
  useGlobalConfigStore.setState({ config: {} });
  const { result } = renderHook(useFilePreviewDisabled);
  act(() => {
    useGlobalConfigStore.setState({
      config: { ["DISABLE_FILE_PREVIEW"]: "true" },
    });
  });
  expect(result.current).toBe(true);
  act(() => {
    useGlobalConfigStore.setState({
      config: { ["DISABLE_FILE_PREVIEW"]: "false" },
    });
  });
  expect(result.current).toBe(false);
});
