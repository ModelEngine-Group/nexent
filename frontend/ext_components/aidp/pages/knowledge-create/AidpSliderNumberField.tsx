// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import React from "react";
import { InputNumber, Slider } from "antd";

import styles from "@/ext_components/aidp/pages/knowledge-create/AidpCreateKbSections.module.css";

interface AidpSliderNumberFieldProps {
  value?: number | null;
  onChange?: (value: number | null) => void;
  min: number;
  max: number;
  step: number;
  validateInteger?: boolean;
  unit?: string;
  precision?: number;
  marks: Record<number, string>;
  ariaLabel: string;
}

const AidpSliderNumberField: React.FC<AidpSliderNumberFieldProps> = ({
  value,
  onChange,
  min,
  max,
  step,
  validateInteger = false,
  unit,
  precision,
  marks,
  ariaLabel,
}) => {
  const safeValue = typeof value === "number" ? value : min;
  const integer = step === 1 && precision === undefined;
  const changeValue = (nextValue: number | null) =>
    onChange?.(
      integer && !validateInteger && nextValue !== null
        ? Math.round(nextValue)
        : nextValue
    );

  return (
    <div className="w-full">
      <div className="flex w-full items-start gap-4">
        <div className={styles.sliderTrackGroup}>
          <Slider
            className="min-w-0 flex-1"
            min={min}
            max={max}
            step={step}
            value={safeValue}
            tooltip={{
              formatter: (sliderValue) => `${sliderValue}${unit || ""}`,
            }}
            onChange={changeValue}
            aria-label={ariaLabel}
          />
          <div className={styles.sliderMarks}>
            <span>{marks[min]}</span>
            <span>{marks[max]}</span>
          </div>
        </div>
        <div className={styles.sliderValueGroup}>
          <InputNumber
            aria-label={ariaLabel}
            className={styles.sliderValueInput}
            min={validateInteger ? undefined : min}
            max={validateInteger ? undefined : max}
            step={step}
            precision={integer && !validateInteger ? 0 : precision}
            onInput={
              validateInteger
                ? (raw) => {
                    if (raw && !/^\d+$/.test(raw)) onChange?.(null);
                  }
                : undefined
            }
            changeOnBlur={!validateInteger}
            controls={false}
            value={value}
            onChange={changeValue}
          />
          <span className={styles.sliderUnit}>{unit || ""}</span>
        </div>
      </div>
    </div>
  );
};

export default AidpSliderNumberField;
