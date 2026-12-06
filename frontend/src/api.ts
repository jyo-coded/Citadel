import { useMutation, useQuery, useQueryClient, type UseQueryOptions } from "@tanstack/react-query";
import { useToast } from "@/components/toast";

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: unknown,
  ) {
    super(message);
  }
}

function cookie(name: string): string | undefined {
  return document.cookie
    .split("; ")
    .find((part) => part.startsWith(`${name}=`))
    ?.slice(name.length + 1);
}

async function send<T>(method: string, path: string, body?: unknown, retried = false): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") {
    const token = cookie("citadel_csrf");
    if (token) headers["X-CSRF-Token"] = decodeURIComponent(token);
  }
  let response: Response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      credentials: "same-origin",
    });
  } catch {
    throw new ApiError(0, "network", "Cannot reach the server. Check the venue network and try again.");
  }
  const data = response.status === 204 ? null : await response.json().catch(() => null);
  if (!response.ok) {
    const err = data?.error;
    if (response.status === 403 && err?.code === "csrf" && !retried) {
      await fetch("/api/auth/csrf", { credentials: "same-origin" });
      return send<T>(method, path, body, true);
    }
    throw new ApiError(response.status, err?.code ?? "http_error", err?.message ?? `Request failed (${response.status})`, err?.details);
  }
  return data as T;
}

export const api = {
  get: <T>(path: string) => send<T>("GET", path),
  post: <T>(path: string, body: unknown = {}) => send<T>("POST", path, body),
  put: <T>(path: string, body: unknown = {}) => send<T>("PUT", path, body),
  patch: <T>(path: string, body: unknown = {}) => send<T>("PATCH", path, body),
  del: <T>(path: string) => send<T>("DELETE", path),
};

/** Query keyed by its path, so realtime events can invalidate by path fragment. */
export function useApi<T>(path: string | null, options?: Partial<UseQueryOptions<T>>) {
  return useQuery<T>({
    queryKey: [path],
    queryFn: () => api.get<T>(path as string),
    enabled: path !== null,
    ...options,
  });
}

type Method = "post" | "put" | "patch" | "del";

/** Mutation helper: shows errors as toasts and refreshes queries whose path contains any of `invalidate`. */
export function useAction<TBody = unknown, TResult = unknown>(
  method: Method,
  path: string | ((body: TBody) => string),
  options: { invalidate?: string[]; success?: string | ((result: TResult) => string | null); silent?: boolean } = {},
) {
  const client = useQueryClient();
  const toast = useToast();
  return useMutation<TResult, ApiError, TBody>({
    mutationFn: (body: TBody) => {
      const url = typeof path === "function" ? path(body) : path;
      if (method === "del") return api.del<TResult>(url);
      return api[method]<TResult>(url, body ?? {});
    },
    onSuccess: (result) => {
      const fragments = options.invalidate ?? [];
      if (fragments.length) {
        client.invalidateQueries({
          predicate: (query) => {
            const key = String(query.queryKey[0] ?? "");
            return fragments.some((f) => key.includes(f));
          },
        });
      }
      const message = typeof options.success === "function" ? options.success(result) : options.success;
      if (message) toast.show({ title: message, tone: "ok" });
    },
    onError: (error) => {
      if (!options.silent) toast.show({ title: error.message, tone: "danger" });
    },
  });
}

export function invalidateMatching(client: ReturnType<typeof useQueryClient>, fragments: string[]) {
  client.invalidateQueries({
    predicate: (query) => {
      const key = String(query.queryKey[0] ?? "");
      return fragments.length === 0 || fragments.some((f) => key.includes(f));
    },
  });
}
