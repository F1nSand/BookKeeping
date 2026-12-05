import { API_BASE_URL, API_PREFIX, API_TRANSPORT, CLOUD_ENV_ID, CLOUD_SERVICE } from "../config";

interface ApiResponse<T> {
  code: number;
  message: string;
  data: T;
  request_id: string;
}

export class ApiError extends Error {
  readonly statusCode: number;
  readonly code: number;

  constructor(message: string, statusCode: number, code?: number) {
    super(message);
    this.name = "ApiError";
    this.statusCode = statusCode;
    this.code = typeof code === "number" ? code : statusCode;
  }
}

export type ApiMethod = "GET" | "POST" | "PATCH" | "DELETE";

export function request<T>(
  path: string, method: ApiMethod, body?: object, token?: string,
): Promise<T> {
  return new Promise((resolve, reject) => {
    const header = token ? { Authorization: `Bearer ${token}` } : {};
    function success({ statusCode, data }: { statusCode: number; data: ApiResponse<T> }) {
      if (statusCode >= 200 && statusCode < 300 && data && data.code === 0) {
        resolve(data.data);
        return;
      }
      reject(new ApiError(
        (data && data.message) || `HTTP ${statusCode}`,
        statusCode,
        data ? data.code : undefined,
      ));
    }
    function fail() {
      reject(new Error("暂时无法连接服务器，请检查网络和后端服务"));
    }
    if (API_TRANSPORT.mode === "cloud") {
      if (!wx.cloud || typeof wx.cloud.callContainer !== "function") {
        reject(new Error("当前微信版本不支持云托管连接，请升级微信"));
        return;
      }
      wx.cloud.callContainer({
        config: { env: CLOUD_ENV_ID },
        path: API_PREFIX + path,
        header: { ...header, "X-WX-SERVICE": CLOUD_SERVICE },
        method,
        data: body,
        success,
        fail,
      });
      return;
    }
    wx.request<ApiResponse<T>>({
      url: API_BASE_URL + path, method, data: body, header, timeout: 10000, success, fail,
    });
  });
}

export function get<T>(path: string): Promise<T> {
  return request<T>(path, "GET");
}
