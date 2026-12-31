const DEFAULT_API_BASE_URL = "http://localhost:8000/api/v1";

function removeTrailingSlash(value: string): string {
  return value.replace(/\/$/, "");
}

const apiBaseUrl = removeTrailingSlash(
  process.env.NEXT_PUBLIC_API_URL ?? DEFAULT_API_BASE_URL,
);

export const publicEnv = Object.freeze({
  apiBaseUrl,
  // The Kohda panel routes live beside /api/v1 on the same API server.
  kohdaPanelApiBase: apiBaseUrl.replace(/\/api\/v1$/, ""),
});
