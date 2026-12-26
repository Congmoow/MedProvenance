import createClient from "openapi-fetch";
import type { paths } from "./api-schema";

export function createMedProvenanceClient(baseUrl?: string) {
  return createClient<paths>({
    baseUrl: baseUrl ?? process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1",
  });
}
