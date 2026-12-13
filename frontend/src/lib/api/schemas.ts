import { z } from "zod";

export const currencySchema = z.string().regex(/^[A-Z]{3}$/);
export const pageLimit = z.int().min(1).max(100).default(20);
export const nextCursor = z.string().min(1).max(512).nullable();
