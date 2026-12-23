// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import JSZip from "jszip";

/**
 * Data structure for importing an agent
 */
export interface ImportAgentData {
  agent_id: number;
  agent_info: Record<string, any>;
  mcp_info?: Array<{
    mcp_server_name: string;
    mcp_url: string;
  }>;
  business_logic_model_id?: number | null;
  business_logic_model_name?: string | null;
  skills?: Array<{ skill_name: string; skill_zip_base64: string }>;
}

/** Consolidate legacy fields only when decoding an external Agent file. */
export function normalizeImportedAgentPrompt(fields: Record<string, unknown>): Record<string, unknown> {
  const values = { ...fields };
  const keys = ["prompt", "duty_prompt", "constraint_prompt", "constraints_prompt", "few_shots_prompt", "few_shot_prompts"];
  for (const key of keys) {
    if (values[key] != null && typeof values[key] !== "string") {
      throw new Error(`${key} must be a string or null`);
    }
  }
  const consumeAlias = (canonical: string, legacy: string): string | null | undefined => {
    if (legacy in values) {
      if (canonical in values && values[canonical] !== values[legacy]) {
        throw new Error(`${canonical} and legacy ${legacy} must not conflict`);
      }
      if (!(canonical in values)) values[canonical] = values[legacy];
      delete values[legacy];
    }
    return values[canonical] as string | null | undefined;
  };
  consumeAlias("prompt", "duty_prompt");
  const constraint = consumeAlias("constraint_prompt", "constraints_prompt") ?? "";
  const examples = consumeAlias("few_shots_prompt", "few_shot_prompts") ?? "";
  delete values.constraint_prompt;
  delete values.few_shots_prompt;
  const hasContent = (value: string) => /[^ \t\n\r]/.test(value);
  if (hasContent(constraint) || hasContent(examples)) {
    values.prompt = [["Responsibilities", values.prompt ?? ""], ["Constraints", constraint], ["Examples", examples]]
      .filter(([, content]) => hasContent(content as string))
      .map(([title, content]) => `# ${title}\n${content}`)
      .join("\n\n");
  }
  return values;
}

/**
 * Convert ArrayBuffer to base64 string
 * Uses chunking for better performance with large files
 */
export const arrayBufferToBase64 = (buffer: ArrayBuffer): string => {
  let binary = "";
  const bytes = new Uint8Array(buffer);
  const chunkSize = 0x8000;

  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...chunk);
  }

  return btoa(binary);
};

/**
 * Extract skill name from ZIP path (e.g. "skills/my-skill.zip" -> "my-skill")
 */
export const extractSkillNameFromPath = (path: string): string => {
  const filename = path.split("/").pop() || "";
  return filename.replace(/\.zip$/i, "");
};

export interface ParseAgentFileOptions {
  onFileNotFound?: (message: string) => void;
  onParseError?: (message: string) => void;
  onValidationError?: (message: string) => void;
  onGenericError?: (error: unknown) => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

/**
 * Parse an agent import file (JSON or ZIP)
 * Returns the parsed ImportAgentData or null if parsing failed
 */
export async function parseAgentImportFile(
  file: File,
  options: ParseAgentFileOptions = {}
): Promise<ImportAgentData | null> {
  const { onFileNotFound, onParseError, onValidationError } = options;
  const filename = file.name.toLowerCase();

  if (!filename.endsWith(".json") && !filename.endsWith(".zip")) {
    onParseError?.("businessLogic.config.error.agentImportUnsupportedFile");
    return null;
  }

  try {
    let zip: JSZip | undefined;
    let content: string;
    if (filename.endsWith(".zip")) {
      try {
        zip = await JSZip.loadAsync(file);
      } catch {
        onParseError?.("businessLogic.config.error.agentImportInvalidZip");
        return null;
      }
      const agentJsonFile = zip.file("agent.json");
      if (!agentJsonFile) {
        onFileNotFound?.(
          "businessLogic.config.error.agentImportMissingAgentJson"
        );
        return null;
      }
      content = await agentJsonFile.async("string");
    } else {
      content = await file.text();
    }

    let agentData: ImportAgentData;
    try {
      agentData = JSON.parse(content);
    } catch {
      onParseError?.("businessLogic.config.error.agentImportInvalidJson");
      return null;
    }

    const invalidStructureKey =
      "businessLogic.config.error.agentImportInvalidStructure";
    if (!isRecord(agentData) || !isRecord(agentData.agent_info)) {
      onValidationError?.(invalidStructureKey);
      return null;
    }

    const rawAgentId: unknown = agentData.agent_id;
    const agentId =
      typeof rawAgentId === "number" || typeof rawAgentId === "string"
        ? Number(rawAgentId)
        : NaN;
    if (
      !Number.isSafeInteger(agentId) ||
      agentId <= 0 ||
      !Object.hasOwn(agentData.agent_info, String(agentId))
    ) {
      onValidationError?.(invalidStructureKey);
      return null;
    }

    const { mcp_info, skills: embeddedSkills } = agentData;
    if (
      (mcp_info != null &&
        (!Array.isArray(mcp_info) || !mcp_info.every(isRecord))) ||
      (!zip &&
        embeddedSkills != null &&
        (!Array.isArray(embeddedSkills) || !embeddedSkills.every(isRecord)))
    ) {
      onValidationError?.(invalidStructureKey);
      return null;
    }

    let agentInfo: ImportAgentData["agent_info"];
    try {
      agentInfo = Object.fromEntries(
        Object.entries(agentData.agent_info).map(([id, fields]) => {
          if (!isRecord(fields)) {
            throw new Error("Agent entries must be objects");
          }
          return [id, normalizeImportedAgentPrompt(fields)];
        })
      );
    } catch {
      onValidationError?.(invalidStructureKey);
      return null;
    }

    if (zip) {
      const skills: Array<{ skill_name: string; skill_zip_base64: string }> =
        [];
      const skillsFolder = zip.folder("skills");
      if (skillsFolder) {
        const skillFiles = Object.keys(zip.files).filter(
          (name) =>
            name.startsWith("skills/") && name.toLowerCase().endsWith(".zip")
        );
        for (const skillFileName of skillFiles) {
          const skillZipFile = zip.file(skillFileName);
          if (skillZipFile) {
            const skillZipContent = await skillZipFile.async("arraybuffer");
            const base64 = arrayBufferToBase64(skillZipContent);
            const skillName = extractSkillNameFromPath(skillFileName);
            skills.push({
              skill_name: skillName,
              skill_zip_base64: base64,
            });
          }
        }
      }
      agentData.skills = skills;
    }

    return { ...agentData, agent_id: agentId, agent_info: agentInfo };
  } catch (error) {
    options.onGenericError?.(error);
    return null;
  }
}

/**
 * Trigger file input click and return a Promise that resolves with the selected file
 * Returns null if no file was selected
 */
export function selectFile(
  accept: string = ".json,.zip"
): Promise<File | null> {
  return new Promise((resolve) => {
    const fileInput = document.createElement("input");
    fileInput.type = "file";
    fileInput.accept = accept;
    fileInput.addEventListener("cancel", () => resolve(null), { once: true });

    fileInput.onchange = (event) => {
      const file = (event.target as HTMLInputElement).files?.[0];
      resolve(file || null);
    };

    fileInput.click();
  });
}

/**
 * Open import wizard with file selection
 * This is a convenience function that combines file selection and parsing
 */
export async function openImportWizardWithFile(
  options: ParseAgentFileOptions & {
    onSuccess: (data: ImportAgentData) => void;
    message?: { error: (msg: string) => void };
    t?: (key: string) => string;
    log?: { error: (...args: unknown[]) => void };
  }
): Promise<void> {
  const { onSuccess, message, t, log, ...parseOptions } = options;
  const file = await selectFile(".json,.zip");

  if (!file) return;

  const showError = (key: string) => message?.error(t?.(key) || key);
  const data = await parseAgentImportFile(file, {
    onFileNotFound: (msgKey) => {
      parseOptions.onFileNotFound?.(msgKey);
      showError(msgKey);
    },
    onParseError: (msgKey) => {
      parseOptions.onParseError?.(msgKey);
      showError(msgKey);
    },
    onValidationError: (msgKey) => {
      parseOptions.onValidationError?.(msgKey);
      showError(msgKey);
    },
    onGenericError: (error) => {
      parseOptions.onGenericError?.(error);
      log?.error?.("Failed to read import file:", error);
      showError("businessLogic.config.error.agentImportReadFailed");
    },
  });

  if (data) {
    onSuccess(data);
  }
}
