import { createContext, useContext } from "react";
import type { User } from "./api";
import type { Role, WorkspaceDetail } from "./types";

interface Current {
  user: User;
  workspace: WorkspaceDetail;
  /** Prefix for API paths in this workspace. */
  base: string;
  /** Prefix for links in this workspace. */
  home: string;
  can: (role: Role) => boolean;
}

export const WorkspaceContext = createContext<Current | null>(null);

export const RANK: Record<Role, number> = { VIEWER: 0, MEMBER: 1, ADMIN: 2, OWNER: 3 };

export function useWorkspace(): Current {
  const value = useContext(WorkspaceContext);
  if (!value) throw new Error("useWorkspace needs a workspace route above it");
  return value;
}
