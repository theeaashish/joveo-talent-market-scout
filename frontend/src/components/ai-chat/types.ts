import type { Model } from "./constants";

export type DataAttributes = Record<`data-${string}`, string | undefined>;

export interface ChatModelOption {
  id: Model;
  label: string;
  shortLabel?: string;
  description?: string;
  disabled?: boolean;
}

export type ComposerStatus =
  "idle" | "submitting" | "streaming" | "cancelling" | "error";

export type ComposerMode = "chat" | "plan" | "agent";

export type AttachmentStatus = "uploading" | "ready" | "error";

export interface ComposerAttachment {
  id: string;
  name: string;
  mimeType: string;
  size: number;
  status: AttachmentStatus;
}

export interface ProjectInfo {
  id: string;
  name: string;
}

export interface ComposerSubmitData {
  text: string;
  model: Model;
  effort: number;
  mode: ComposerMode;
  attachments: ComposerAttachment[];
}
