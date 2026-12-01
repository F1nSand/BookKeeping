import { API_BASE_URL } from "../config";

interface ApiResponse<T> {
  code: number;
  message: string;
  data: T;
  request_id: string;
}

export class ApiError extends Error {
  readonly statusCode: number;

  constructor(message: string, statusCode: number) {
    super(message);
    this.name = "ApiError";
    this.statusCode = statusCode;
  }
}

export type ApiMethod = "GET" | "POST" | "PATCH" | "DELETE";

export function request<T>(
  path: string, method: ApiMethod, body?: object, token?: string,
): Promise<T> {
  return new Promise((resolve, reject) => {
    wx.request<ApiResponse<T>>({
      url: API_BASE_URL + path,
      method,
      data: body,
      header: token ? { Authorization: "Bearer " + token } : {},
      timeout: 10000,
      success({ statusCode, data }) {
        if (statusCode >= 200 && statusCode < 300 && data && data.code === 0) {
          resolve(data.data);
          return;
        }

        reject(new ApiError((data && data.message) || `HTTP ${statusCode}`, statusCode));
      },
      fail() {
        reject(new Error("暂时无法连接后端，请检查网络后重试"));
      },
    });
  });
}

export function get<T>(path: string): Promise<T> {
  return request<T>(path, "GET");
}
