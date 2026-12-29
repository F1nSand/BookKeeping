import { authenticated } from "./session";

export type ApiTokenScope = "read" | "write";
export type ApiTokenStatus = "active" | "revoked" | "expired";

export interface ApiTokenItem {
  id: number;
  name: string;
  token_prefix: string;
  scopes: ApiTokenScope[];
  default_ledger_id: number | null;
  default_ledger_name: string | null;
  default_ledger_kind: "personal" | "shared" | null;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
  status: ApiTokenStatus;
}

export interface ApiTokenCreated extends ApiTokenItem {
  token: string;
  mcp_endpoint: string;
}

export interface ApiTokenListResponse {
  items: ApiTokenItem[];
  mcp_endpoint: string;
}

export interface ApiTokenCreateInput {
  name: string;
  scopes: ApiTokenScope[];
  default_ledger_id: number | null;
  expires_in_days: number | null;
}

export interface ApiTokenUpdateInput {
  name?: string;
  default_ledger_id?: number | null;
}

export function listApiTokens(userId: number): Promise<ApiTokenListResponse> {
  return authenticated<ApiTokenListResponse>(userId, "/api-tokens");
}

export function createApiToken(userId: number, body: ApiTokenCreateInput): Promise<ApiTokenCreated> {
  return authenticated<ApiTokenCreated>(userId, "/api-tokens", "POST", body);
}

export function updateApiToken(
  userId: number, tokenId: number, body: ApiTokenUpdateInput,
): Promise<ApiTokenItem> {
  return authenticated<ApiTokenItem>(userId, "/api-tokens/" + tokenId, "PATCH", body);
}

export function revokeApiToken(userId: number, tokenId: number): Promise<{ revoked: boolean; id: number }> {
  return authenticated<{ revoked: boolean; id: number }>(userId, "/api-tokens/" + tokenId, "DELETE");
}
