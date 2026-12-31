// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

"use client";

import { useCallback, useMemo, type ReactNode } from "react";
import { sanitizeAidpTableHtml } from "@/ext_components/aidp/shared/utils/aidpTableHtml";
import styles from "./AidpSemanticChunks.module.css";

/** Older AIDP versions return pipe-delimited rows, sometimes with Markdown borders. */
function parsePipeTable(text: string) {
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const rows = lines
    .filter((line) => line.includes("|"))
    .map((line) =>
      line
        .replace(/^\||\|$/g, "")
        .split("|")
        .map((cell) => cell.trim())
    );
  if (rows.length < 2 || rows[0].length < 2) return null;
  if (rows[1].every((cell) => /^:?-{3,}:?$/.test(cell))) rows.splice(1, 1);
  return {
    caption: lines.filter((line) => !line.includes("|")).join(" "),
    rows,
  };
}

interface AidpChunkTableProps {
  text: string;
  enabled: boolean;
  children: ReactNode;
}

/** Only mount rebuilt table nodes. Unrecognized data keeps the caller's text view. */
export default function AidpChunkTable({
  text,
  enabled,
  children,
}: AidpChunkTableProps) {
  const html = useMemo(
    () => (enabled ? sanitizeAidpTableHtml(text) : null),
    [enabled, text]
  );
  const pipes = useMemo(
    () => (enabled && !html ? parsePipeTable(text) : null),
    [enabled, html, text]
  );
  const mountTable = useCallback(
    (node: HTMLDivElement | null) => {
      if (!node || !html) return;
      node.replaceChildren(html.table);
      return () => html.table.remove();
    },
    [html]
  );

  if (!html && !pipes) return children;
  const caption = html?.caption.trim() ?? pipes?.caption;
  const trailingText = html?.trailingText.trim();
  return (
    <div className={styles.chunkTableWrap}>
      {caption && <div className={styles.chunkTableCaption}>{caption}</div>}
      {html ? (
        <div ref={mountTable} className={styles.chunkTableScroll} />
      ) : (
        pipes && (
          <div className={styles.chunkTableScroll}>
            <table className={styles.chunkTable}>
              <thead>
                <tr>
                  {pipes.rows[0].map((cell, index) => (
                    <th key={index}>{cell}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {pipes.rows.slice(1).map((row, rowIndex) => (
                  <tr key={rowIndex}>
                    {row.map((cell, cellIndex) => (
                      <td key={cellIndex}>{cell}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      )}
      {trailingText && (
        <div className={styles.chunkTableNote}>{trailingText}</div>
      )}
    </div>
  );
}
