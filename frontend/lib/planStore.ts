// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { PlanData } from "@/types/planning";

export function createPlanStore() {
  const listeners = new Set<() => void>();
  let generation = Symbol();
  return {
    data: null as PlanData | null,
    activate() {
      generation = Symbol();
      return generation;
    },
    isCurrent(value: symbol) {
      return generation === value;
    },
    set(newData: PlanData | null) {
      this.data = newData
        ? { ...newData, steps: newData.steps.map((step) => ({ ...step })) }
        : null;
      listeners.forEach((listener) => listener());
    },
    updateStep(stepId: string, status: string) {
      if (!this.data || !this.data.steps.some((step) => step.id === stepId))
        return;
      this.data = {
        ...this.data,
        steps: this.data.steps.map((step) =>
          step.id === stepId ? { ...step, status } : step
        ),
      };
      listeners.forEach((listener) => listener());
    },
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

const runtimePlanStores = new WeakMap<
  object,
  Map<string, ReturnType<typeof createPlanStore>>
>();
export function getRuntimePlanStore(runtime: object, threadId: string) {
  let stores = runtimePlanStores.get(runtime);
  if (!stores) {
    stores = new Map();
    runtimePlanStores.set(runtime, stores);
  }
  let store = stores.get(threadId);
  if (!store) {
    store = createPlanStore();
    stores.set(threadId, store);
  }
  return store;
}
