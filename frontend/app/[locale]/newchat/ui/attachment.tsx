// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { type FC, type ReactNode, useState, useEffect } from "react";
import {
  ArchiveIcon,
  CodeIcon,
  DownloadIcon,
  FileIcon,
  FileSpreadsheetIcon,
  FileTextIcon,
  ImageIcon,
  MusicIcon,
  PlusIcon,
  PresentationIcon,
  UploadIcon,
  VideoIcon,
  XIcon,
} from "lucide-react";
import {
  ComposerPrimitive,
  MessagePrimitive,
  AttachmentPrimitive,
  type CompleteAttachment,
} from "@assistant-ui/react";
import { TooltipIconButton } from "./tooltip-icon-button";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader } from "@/components/ui/dialog";
import { FilePreviewDrawer } from "@/components/common/filePreviewDrawer";
import { storageService } from "@/services/storageService";
import { useFilePreviewDisabled } from "@/hooks/useFilePreviewDisabled";
import log from "@/lib/logger";
import { type AttachmentType } from "../utils/attachment-type";
import { cn } from "@/lib/utils";
import { useTranslation } from "react-i18next";

const useFileSrc = (file: File | undefined) => {
  const [src, setSrc] = useState<string | undefined>(undefined);

  useEffect(() => {
    if (!file) {
      setSrc(undefined);
      return;
    }

    const objectUrl = URL.createObjectURL(file);
    setSrc(objectUrl);

    return () => {
      URL.revokeObjectURL(objectUrl);
    };
  }, [file]);

  return src;
};

export const getFileIcon = (
  filename: string | undefined,
  contentType?: string
) => {
  const ext = filename?.split(".").pop()?.toLowerCase() || "";
  const mimeType = contentType?.toLowerCase() || "";

  if (
    ["jpg", "jpeg", "png", "gif", "webp", "svg", "bmp", "ico"].includes(ext)
  ) {
    return null; // Will show thumbnail instead
  }
  if (
    ["doc", "docx", "odt", "rtf", "txt"].includes(ext) ||
    mimeType.includes("word")
  ) {
    return <FileTextIcon className="size-5" />;
  }
  if (
    ["xls", "xlsx", "csv", "ods"].includes(ext) ||
    mimeType.includes("spreadsheet") ||
    mimeType.includes("excel")
  ) {
    return <FileSpreadsheetIcon className="size-5" />;
  }
  if (
    ["ppt", "pptx", "odp"].includes(ext) ||
    mimeType.includes("presentation")
  ) {
    return <PresentationIcon className="size-5" />;
  }
  if (["pdf"].includes(ext) || mimeType.includes("pdf")) {
    return <FileTextIcon className="size-5" />;
  }
  if (
    ["zip", "rar", "7z", "tar", "gz"].includes(ext) ||
    mimeType.includes("zip") ||
    mimeType.includes("archive")
  ) {
    return <ArchiveIcon className="size-5" />;
  }
  if (
    ["mp4", "avi", "mov", "wmv", "mkv", "webm"].includes(ext) ||
    mimeType.includes("video")
  ) {
    return <VideoIcon className="size-5" />;
  }
  if (
    ["mp3", "wav", "ogg", "flac", "aac", "m4a"].includes(ext) ||
    mimeType.includes("audio")
  ) {
    return <MusicIcon className="size-5" />;
  }
  if (
    [
      "js",
      "ts",
      "jsx",
      "tsx",
      "py",
      "java",
      "cpp",
      "c",
      "h",
      "css",
      "html",
      "json",
      "xml",
      "yaml",
      "yml",
    ].includes(ext)
  ) {
    return <CodeIcon className="size-5" />;
  }

  return <FileIcon className="size-5" />;
};

const formatFileSize = (size: number | undefined) => {
  if (size === undefined) return "";
  if (size < 1024) return `${size} B`;

  const units = ["KB", "MB", "GB", "TB"];
  let value = size / 1024;
  let unitIndex = 0;

  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex += 1;
  }

  const precision = value >= 10 ? 0 : 1;
  return `${value.toFixed(precision)} ${units[unitIndex]}`;
};

interface AttachmentViewModel {
  name?: string;
  type?: string;
  contentType?: string;
  file?: File;
  size?: number;
  content?: Array<{ type: string; image?: string; data?: string }>;
  object_name?: string;
  url?: string;
  presigned_url?: string;
  preview_url?: string;
  download_url?: string;
}

export const triggerUrlDownload = (url: string, filename: string) => {
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  window.setTimeout(() => link.remove(), 100);
};

const AttachmentPreview: FC<{
  attachment: AttachmentViewModel;
  mode: "composer" | "message";
}> = ({ attachment, mode }) => {
  const { t } = useTranslation();
  const [isLocalPreviewOpen, setIsLocalPreviewOpen] = useState(false);
  const [isRemotePreviewOpen, setIsRemotePreviewOpen] = useState(false);
  const filePreviewDisabled = useFilePreviewDisabled();

  const type: AttachmentType =
    attachment.type === "image" ||
    attachment.type === "document" ||
    attachment.type === "file"
      ? attachment.type
      : "file";
  const name = attachment.name || "Untitled";
  const contentType = attachment.contentType;
  const extension = name.split(".").pop()?.toLowerCase() || "";
  const isHtml =
    extension === "html" ||
    extension === "htm" ||
    contentType?.split(";")[0]?.trim().toLowerCase() === "text/html";
  const isImage =
    type === "image" ||
    contentType?.startsWith("image/") === true ||
    ["jpg", "jpeg", "png", "gif", "webp", "svg", "bmp", "ico"].includes(
      extension
    );
  const isComposer = mode === "composer";
  const localImageUrl = useFileSrc(
    isComposer && isImage ? attachment.file : undefined
  );
  const objectName = attachment.object_name || "";
  const stablePreviewUrl = objectName
    ? storageService.getPreviewUrl(objectName, name)
    : undefined;
  const remoteFileUrl =
    stablePreviewUrl ||
    attachment.preview_url ||
    attachment.presigned_url ||
    attachment.url ||
    attachment.content?.[0]?.image ||
    attachment.content?.[0]?.data;
  const thumbnailUrl = isComposer ? localImageUrl : remoteFileUrl;
  const localHtmlFile = isComposer && isHtml ? attachment.file : undefined;
  const canOpenLocalPreview = Boolean(localImageUrl || localHtmlFile);
  const htmlPreviewUrl = isHtml
    ? remoteFileUrl || attachment.download_url
    : undefined;
  const canOpenRemotePreview = Boolean(
    objectName || attachment.preview_url || htmlPreviewUrl
  );
  // Deployments that cannot render previews turn sent documents into
  // downloads; images preview without the PDF engine and stay previewable.
  const downloadsOnClick = !isComposer && filePreviewDisabled && !isImage;
  const canDownload = Boolean(
    attachment.download_url || objectName || remoteFileUrl
  );
  const isCardActionable = downloadsOnClick ? canDownload : true;

  const handleCardClick = () => {
    if (isComposer) {
      if (canOpenLocalPreview) setIsLocalPreviewOpen(true);
      return;
    }
    if (downloadsOnClick) {
      void handleDownload();
      return;
    }
    if (canOpenRemotePreview) setIsRemotePreviewOpen(true);
  };

  const handleDownload = async () => {
    try {
      if (attachment.download_url) {
        triggerUrlDownload(attachment.download_url, name);
      } else if (objectName) {
        await storageService.downloadFile(objectName, name);
      } else if (remoteFileUrl) {
        triggerUrlDownload(remoteFileUrl, name);
      }
    } catch (error) {
      log.error("Failed to download attachment:", error);
    }
  };

  if (isComposer) {
    const fileSize = formatFileSize(attachment.file?.size ?? attachment.size);
    const CardContent = canOpenLocalPreview ? "button" : "div";
    return (
      <>
        <div className="flex w-60 max-w-full items-center gap-1 rounded-lg border border-[var(--color-border-separator)] bg-card p-2">
          <CardContent
            className={cn(
              "flex min-w-0 flex-1 items-center gap-2 text-left",
              canOpenLocalPreview &&
                "rounded-base focus-visible:outline-2 focus-visible:outline-primary"
            )}
            type={canOpenLocalPreview ? "button" : undefined}
            onClick={canOpenLocalPreview ? handleCardClick : undefined}
            aria-label={
              canOpenLocalPreview
                ? t("chat.attachments.preview", { name })
                : undefined
            }
          >
            <span className="flex size-9 shrink-0 items-center justify-center overflow-hidden rounded-base bg-brand-soft text-primary">
              {isImage && thumbnailUrl ? (
                <img
                  src={thumbnailUrl}
                  alt=""
                  className="size-full object-cover"
                />
              ) : (
                (getFileIcon(name, contentType) ?? (
                  <ImageIcon className="size-5" />
                ))
              )}
            </span>
            <span className="min-w-0 flex-1">
              <span
                className="block truncate text-sm font-medium leading-5 text-foreground"
                title={name}
              >
                {name}
              </span>
              {fileSize && (
                <span className="block text-xs leading-4 text-[var(--color-text-secondary)]">
                  {fileSize}
                </span>
              )}
            </span>
          </CardContent>
          <AttachmentPrimitive.Remove
            type="button"
            aria-label={t("chat.attachments.remove", { name })}
            className="flex size-7 shrink-0 cursor-pointer items-center justify-center rounded-base text-foreground hover:bg-accent"
          >
            <XIcon className="size-4" />
          </AttachmentPrimitive.Remove>
        </div>

        {localHtmlFile ? (
          <FilePreviewDrawer
            open={isLocalPreviewOpen}
            onClose={() => setIsLocalPreviewOpen(false)}
            source="local"
            file={localHtmlFile}
          />
        ) : (
          <Dialog
            open={isLocalPreviewOpen}
            onOpenChange={setIsLocalPreviewOpen}
          >
            <DialogContent
              className="flex max-h-[80vh] max-w-3xl flex-col p-0"
              onOpenAutoFocus={(event) => event.preventDefault()}
            >
              <DialogHeader className="border-b px-4 py-3">
                <h2 className="truncate text-base font-medium">{name}</h2>
              </DialogHeader>
              {localImageUrl && (
                <div className="flex min-h-0 flex-1 items-center justify-center p-4">
                  <img
                    src={localImageUrl}
                    alt={name}
                    className="max-h-[calc(70vh-60px)] max-w-full object-contain"
                  />
                </div>
              )}
            </DialogContent>
          </Dialog>
        )}
      </>
    );
  }

  return (
    <>
      <div className="group/attachment relative inline-flex">
        <div
          className={`flex max-w-65 items-center gap-3 rounded-xl border py-2 pl-2 text-left transition-colors hover:border-blue-200 hover:bg-blue-50 ${
            isComposer ? "pr-3" : "pr-2"
          } ${isComposer && !isImage ? "cursor-default" : "cursor-pointer"}`}
          onClick={handleCardClick}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              handleCardClick();
            }
          }}
          role={isCardActionable ? "button" : undefined}
          tabIndex={isCardActionable ? 0 : undefined}
          aria-label={
            !isCardActionable
              ? undefined
              : downloadsOnClick
                ? t("filePreview.download")
                : t("chat.attachments.preview", { name })
          }
        >
          <div className="flex size-10 shrink-0 items-center justify-center overflow-hidden rounded-xl bg-blue-100 text-blue-600 dark:bg-blue-900 dark:text-blue-300">
            {isImage && thumbnailUrl ? (
              <img
                src={thumbnailUrl}
                alt={name}
                className="size-full object-cover"
              />
            ) : (
              getFileIcon(name, contentType)
            )}
          </div>
          <div className="min-w-0 flex-1">
            <p className="max-w-[120px] truncate text-sm leading-5 text-blue-900 dark:text-blue-100">
              {name}
            </p>
            <p className="max-w-[120px] truncate text-xs text-blue-600 dark:text-blue-400">
              {formatFileSize(attachment.file?.size ?? attachment.size)}
            </p>
          </div>
          {!isComposer && (
            <TooltipIconButton
              tooltip={t("chat.attachments.download")}
              type="button"
              className="size-7 shrink-0 text-blue-700 hover:bg-blue-100 dark:text-blue-200 dark:hover:bg-blue-800"
              onClick={(event) => {
                event.preventDefault();
                event.stopPropagation();
                void handleDownload();
              }}
            >
              <DownloadIcon className="size-4" />
            </TooltipIconButton>
          )}
        </div>

        {isComposer && (
          <AttachmentPrimitive.Remove
            aria-label={t("chat.attachments.remove", { name })}
            className="absolute -right-1 -top-1 flex size-5 cursor-pointer items-center justify-center rounded-full bg-blue-100 text-blue-700 opacity-0 transition-opacity hover:bg-blue-200 group-hover/attachment:opacity-100 focus:opacity-100 dark:bg-blue-900 dark:text-blue-200 dark:hover:bg-blue-800"
            onPointerDown={(event) => event.stopPropagation()}
            onClick={(event) => event.stopPropagation()}
          >
            <XIcon className="size-3.5" />
          </AttachmentPrimitive.Remove>
        )}
      </div>

      <Dialog open={isLocalPreviewOpen} onOpenChange={setIsLocalPreviewOpen}>
        <DialogContent
          className="flex max-h-[80vh] max-w-3xl flex-col p-0"
          onOpenAutoFocus={(event) => event.preventDefault()}
        >
          <DialogHeader className="border-b px-4 py-3">
            <h2 className="truncate text-base font-medium">{name}</h2>
          </DialogHeader>
          {localImageUrl && (
            <div className="flex min-h-0 flex-1 items-center justify-center p-4">
              <img
                src={localImageUrl}
                alt={name}
                className="max-h-[calc(70vh-60px)] max-w-full object-contain"
              />
            </div>
          )}
        </DialogContent>
      </Dialog>

      {!isComposer && isRemotePreviewOpen && (
        <FilePreviewDrawer
          open={isRemotePreviewOpen}
          objectName={objectName}
          fileName={name}
          fileType={contentType || attachment.type}
          fileSize={attachment.size}
          previewUrl={htmlPreviewUrl}
          downloadUrl={attachment.download_url}
          onClose={() => setIsRemotePreviewOpen(false)}
        />
      )}
    </>
  );
};

interface ComposerAddAttachmentProps {
  label?: string;
  tooltip?: string;
  icon?: ReactNode;
  className?: string;
}

export const ComposerAddAttachment: FC<ComposerAddAttachmentProps> = ({
  label,
  tooltip,
  icon,
  className,
}) => {
  const { t } = useTranslation();

  return (
    <ComposerPrimitive.AddAttachment asChild multiple>
      {label ? (
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className={
            className ??
            "h-8 shrink-0 gap-1.5 px-2 text-base leading-6 text-foreground"
          }
        >
          {icon ?? <UploadIcon className="size-4" />}
          {label}
        </Button>
      ) : (
        <TooltipIconButton
          tooltip={tooltip ?? t("chat.composer.addAttachment")}
          className={className}
        >
          {icon ?? <PlusIcon className="size-4" />}
        </TooltipIconButton>
      )}
    </ComposerPrimitive.AddAttachment>
  );
};

export const ComposerAttachments: FC<{ className?: string }> = ({
  className,
}) => {
  return (
    <div className={cn("flex min-w-0 flex-wrap gap-2", className)}>
      <ComposerPrimitive.Attachments>
        {({ attachment }) => {
          return <AttachmentPreview attachment={attachment} mode="composer" />;
        }}
      </ComposerPrimitive.Attachments>
    </div>
  );
};

export const MessageAttachments: FC<{ align?: "start" | "end" }> = ({
  align = "end",
}) => {
  return (
    <div className="mt-2">
      <div
        className={`flex flex-wrap gap-2 ${align === "start" ? "justify-start" : "justify-end"}`}
      >
        <MessagePrimitive.Attachments>
          {({ attachment }) => {
            return <AttachmentPreview attachment={attachment} mode="message" />;
          }}
        </MessagePrimitive.Attachments>
      </div>
    </div>
  );
};

export const UserMessageAttachments: FC = () => (
  <MessageAttachments align="end" />
);

export const AssistantMessageAttachments: FC<{
  attachments?: CompleteAttachment[];
}> = ({ attachments }) => {
  return (
    <div className="mt-2">
      <div className="flex flex-wrap gap-2 justify-start">
        {(attachments ?? []).map((attachment) => (
          <AttachmentPreview
            key={attachment.id}
            attachment={attachment}
            mode="message"
          />
        ))}
      </div>
    </div>
  );
};
