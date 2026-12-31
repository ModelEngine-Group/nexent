// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.

import type { Rule } from "antd/es/form";
import type { TFunction } from "i18next";

/**
 * The rules of a group name, identical to the ones the backend applies.
 *
 * Surrounding whitespace is not part of a name. The trimmed name must have
 * 1 to {@link GROUP_NAME_MAX_LENGTH} characters, which is the width of the
 * storage column, and it may not contain the separator of the tree location,
 * because that location is displayed as a slash-separated path of names.
 *
 * The form shows the message of the first rule the name breaks, so a request
 * that would be refused by the backend is stopped before it is sent.
 */
export const GROUP_NAME_MAX_LENGTH = 100;
export const GROUP_NAME_PATH_SEPARATOR = "/";

/** The name as the backend stores it: without surrounding whitespace. */
export const trimGroupName = (value: unknown): string =>
  typeof value === "string" ? value.trim() : "";

export const groupNameRules = (t: TFunction): Rule[] => [
  {
    required: true,
    validator: (_rule, value: unknown) => {
      const name = trimGroupName(value);
      if (!name) {
        return Promise.reject(new Error(t("tenantResources.groups.enterName")));
      }
      if (name.length > GROUP_NAME_MAX_LENGTH) {
        return Promise.reject(
          new Error(
            t("tenantResources.groups.nameTooLong", {
              max: GROUP_NAME_MAX_LENGTH,
            })
          )
        );
      }
      if (name.includes(GROUP_NAME_PATH_SEPARATOR)) {
        return Promise.reject(
          new Error(t("tenantResources.groups.nameHasSeparator"))
        );
      }
      return Promise.resolve();
    },
  },
];
