// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import { afterEach, expect, test, vi } from "vitest";
import { ServerDictationAdapter } from "@/app/newchat/adapter/server-dictation-adapter";
import { conversationService } from "@/services/conversationService";

vi.mock("@/services/conversationService", () => ({
  conversationService: {
    stt: {
      createWebSocket: vi.fn(),
      getAudioConstraints: vi.fn(() => ({ audio: true })),
      getAudioContextOptions: vi.fn(() => ({ sampleRate: 16000 })),
      processAudioData: vi.fn(),
    },
  },
}));

test.each([
  ["speech_istreaming", false],
  ["volc.seedasr.sauc.duration", false],
  ["speech_istreaming", true],
  ["volc.seedasr.sauc.duration", true],
] as const)(
  "connects Volcano STT %s with server-managed credentials: %s",
  async (modelName, serverManaged) => {
    const socket = {
      readyState: WebSocket.OPEN,
      onopen: null as (() => void) | null,
      send: vi.fn(),
      close: vi.fn(),
    };
    vi.spyOn(conversationService.stt, "createWebSocket").mockReturnValue(
      socket as unknown as WebSocket
    );
    vi.stubGlobal("navigator", {
      mediaDevices: { getUserMedia: async () => ({ getTracks: () => [] }) },
    });
    const node = { connect: vi.fn(), disconnect: vi.fn() };
    vi.stubGlobal(
      "AudioContext",
      class {
        state = "running";
        createMediaStreamSource = () => node;
        createScriptProcessor = () => node;
        createGain = () => ({ ...node, gain: { value: 1 } });
        close = async () => undefined;
      }
    );
    const session = new ServerDictationAdapter(() => ({
      modelName,
      displayName: modelName,
      modelFactory: "volcengine",
      modelAppid: "test-app",
      accessToken: serverManaged ? "" : "test-token",
      ...(serverManaged ? { hasAccessToken: true } : {}),
      apiConfig: { apiKey: "", modelUrl: "wss://example.test/stt" },
    })).listen();

    try {
      await vi.waitFor(() => expect(socket.onopen).toBeTypeOf("function"));
      socket.onopen?.();
      const sentConfig = JSON.parse(socket.send.mock.calls[0][0]);
      if (serverManaged) {
        expect(sentConfig).toEqual({ language: "zh" });
      } else
        expect(sentConfig).toMatchObject({
          model: modelName,
          model_factory: "volcengine",
          model_appid: "test-app",
          access_token: "test-token",
          base_url: "wss://example.test/stt",
        });
      vi.useFakeTimers();
      const stopped = session.stop();
      if (modelName === "volc.seedasr.sauc.duration") {
        expect(socket.send.mock.calls[1][0]).toEqual(new ArrayBuffer(0));
      } else {
        expect(socket.send).toHaveBeenCalledTimes(1);
      }
      await vi.advanceTimersByTimeAsync(1500);
      await stopped;
    } finally {
      session.cancel();
    }
  }
);

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
