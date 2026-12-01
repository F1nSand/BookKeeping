import type { Category, Tag } from "./ledger";
import { authenticated } from "./session";

export interface ManagedCategory extends Category {
  sort_order: number;
  is_system: boolean;
}

export interface CreatedTag extends Tag {
  created: boolean;
}

export function createTag(userId: number, name: string) {
  return authenticated<CreatedTag>(userId, "/tags", "POST", { name });
}
