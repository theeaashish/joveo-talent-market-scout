import { z } from "zod";

export const errorEnvelopeSchema = z.object({
  error: z.object({
    code: z.string(),
    message: z.string(),
    details: z.json(),
    request_id: z.string().nullable(),
  }),
});

export type ErrorEnvelope = z.infer<typeof errorEnvelopeSchema>;

export class ApiError extends Error {
  constructor(
    readonly kind: "http" | "network" | "invalid_response",
    message: string,
    readonly status?: number,
    readonly headers?: Headers,
    readonly error?: ErrorEnvelope["error"],
  ) {
    super(message);
    this.name = "ApiError";
  }
}
