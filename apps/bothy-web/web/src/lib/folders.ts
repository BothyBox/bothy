// The folders Bothy Files serves on an installed box (Settings > Folders). The
// list and its writes are the settings service's (admin, locked until an admin
// unlocks it); the picker and the effective state are bothy-files', which holds
// the mounts and the rules. A checkout box has neither route: its roots are in
// apps/bothy-files/policy.toml, and apiFetch answers status 0 there.

import { apiFetch } from './http';

export interface Folder {
  name: string;
  path: string;
  capabilities: { write: boolean; projects: boolean };
}

export interface FolderList {
  version: number;
  sources: Folder[];
  locked: boolean;
  error: string | null;
}

export interface FolderStatus {
  /** The host folder everything is chosen from. */
  base: string;
  /** The one folder inside it that may be edited, relative to it; null: none. */
  editArea: string | null;
  sources: Record<string, { ok: boolean; write: boolean; note: string }>;
}

export interface Browse {
  path: string;
  editable: boolean;
  editArea: string | null;
  base: string;
  folders: { name: string; path: string; editable: boolean }[];
  truncated: boolean;
}

const LIST = '/-/api/settings/folders';
const ONE = '/-/api/settings/folder';

export const fetchFolders = (signal?: AbortSignal) => apiFetch<FolderList>(LIST, { signal });

export const fetchFolderStatus = (signal?: AbortSignal) =>
  apiFetch<FolderStatus>('/-/api/files/sources/status', { signal });

export const browseFolder = (path: string, signal?: AbortSignal) =>
  apiFetch<Browse>(`/-/api/files/sources/browse?${new URLSearchParams({ path })}`, { signal });

/** Add `source`, or replace the one named `was`. */
export const saveFolder = (source: Folder, was: string | null, version: number) =>
  apiFetch<FolderList>(ONE, {
    method: 'PUT',
    body: { source, ...(was ? { was } : {}), if_version: version },
  });

export const removeFolder = (name: string, version: number) =>
  apiFetch<FolderList>(`${ONE}/delete`, { body: { name, if_version: version } });

/** A root name from a folder's own name: the service's rule, so the suggestion
 *  is never refused for its shape. */
export function suggestName(path: string, taken: readonly string[]): string {
  const last = path.split('/').pop() || 'home';
  const base = last.toLowerCase().replace(/[^a-z0-9_-]+/g, '-').replace(/^[^a-z]+|-+$/g, '').slice(0, 28) || 'folder';
  let name = base;
  for (let i = 2; taken.includes(name) || name === 'notes'; i++) name = `${base}-${i}`;
  return name;
}

export const NAME_PATTERN = /^[a-z][a-z0-9_-]{0,31}$/;
