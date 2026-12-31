// Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
// Status codes for authentication
export enum USER_ROLES {
  SU = "SU",
  ADMIN = "ADMIN",
  DEV = "DEV",
  USER = "USER",
  OPS = "OPS",
  ASSET_OWNER = "ASSET_OWNER",
}

export const ASSET_OWNER_INVITE_CODE_TYPE = "ASSET_OWNER_INVITE";

/** Virtual tenant ID for asset administrators (matches backend consts.const.ASSET_OWNER). */
export const ASSET_OWNER_TENANT_ID = "asset_owner_tenant_id";
export const DEFAULT_TENANT_ID = "tenant_id";

export const STATUS_CODES = {
  SUCCESS: 200,

  UNAUTHORIZED_HTTP: 401,
  REQUEST_ENTITY_TOO_LARGE: 413,

  INVALID_CREDENTIALS: 1002,
  TOKEN_EXPIRED: 1003,
  UNAUTHORIZED: 1004,
  INVALID_INPUT: 1006,
  AUTH_SERVICE_UNAVAILABLE: 1007,

  SERVER_ERROR: 1005,
};

// Local storage keys (user info only — tokens are in HttpOnly cookies)
export const STORAGE_KEYS = {
  REFRESH_ATTEMPT: "nexent_session_refresh_attempt",
  SESSION: "session",
  USER_INFO: "user_info",
};

// Browser session cookies managed by Gateway
export const COOKIE_NAMES = {
  ACCESS_TOKEN: "nexent_access_token",
  REFRESH_TOKEN: "nexent_refresh_token",
  EXPIRES_AT: "nexent_token_expires_at",
  SCOPE: "nexent_session_scope",
  SIGNED_OUT: "nexent_signed_out",
  OAUTH_PENDING: "nexent_oauth_pending",
} as const;

// Type-safe authentication events (used with authEvents emitter)
export const AUTH_EVENTS = {
  LOGIN_SUCCESS: "auth:login-success",
  REGISTER_SUCCESS: "auth:register-success",
  LOGOUT: "auth:logout",
  SESSION_EXPIRED: "auth:session-expired", // Deprecated: this is an authorization event; prefer AUTHZ_EVENTS.PERMISSION_DENIED.
  TOKEN_REFRESHED: "auth:token-refreshed",
  SERVICE_UNAVAILABLE: "auth:service-unavailable",
  BACK_TO_HOME: "nav:back-to-home",
} as const;

// Type-safe authorization events (used with authzEvents emitter)
export const AUTHZ_EVENTS = {
  PERMISSION_DENIED: "authz:permission-denied",
  PERMISSIONS_READY: "authz:permissions-ready",
  PERMISSIONS_UPDATED: "authz:permissions-updated",
} as const;
