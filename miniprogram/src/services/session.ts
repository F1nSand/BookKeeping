import { ApiError, request } from "./api";
import type { ApiMethod } from "./api";
import { API_STORAGE_NAMESPACE } from "../config";

export interface SessionUser {
  id: number;
  nickname: string;
  timezone: string;
}

interface Session {
  access_token: string;
  user: SessionUser;
}

const storageKey = "qb_session:" + API_STORAGE_NAMESPACE;
let cached: Session | undefined;
let loginInFlight: Promise<Session> | undefined;

function wechatCode(): Promise<string> {
  return new Promise((resolve, reject) => {
    wx.login({
      success(result) {
        if (result.code) resolve(result.code);
        else reject(new Error("微信登录未返回授权码，请重试"));
      },
      fail() {
        reject(new Error("微信登录失败，请重试"));
      },
    });
  });
}

function renewSession(): Promise<Session> {
  if (!loginInFlight) {
    loginInFlight = (async () => {
      try {
        const code = await wechatCode();
        const session = await request<Session>("/auth/wx-login", "POST", { code });
        cached = session;
        wx.setStorageSync(storageKey, session);
        return session;
      } finally {
        loginInFlight = undefined;
      }
    })();
  }
  return loginInFlight;
}

export function cachedUser(): SessionUser | undefined {
  if (!cached) cached = wx.getStorageSync(storageKey) || undefined;
  return cached && cached.user;
}

export function getSession(): Promise<Session> {
  cachedUser();
  return cached ? Promise.resolve(cached) : renewSession();
}

export async function authenticated<T>(
  userId: number, path: string, method: ApiMethod = "GET", data?: object,
): Promise<T> {
  const session = await getSession();
  if (session.user.id !== userId) throw new Error("登录账号已变更，请刷新账单");

  try {
    return await request<T>(path, method, data, session.access_token);
  } catch (error) {
    if (!(error instanceof ApiError) || error.statusCode !== 401) throw error;
  }

  const current = cached && cached.access_token !== session.access_token
    ? cached
    : await renewSession();
  if (current.user.id !== userId) throw new Error("登录账号已变更，请刷新账单");
  return request<T>(path, method, data, current.access_token);
}
