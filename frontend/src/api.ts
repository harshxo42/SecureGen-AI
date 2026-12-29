export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  role: string;
  credits_balance: number;
  credits_reserved: number;
  available_credits: number;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  user: UserProfile;
}

export interface VideoJob {
  id: string;
  user_id: string;
  product_id: string | null;
  status: "queued" | "processing" | "completed" | "failed";
  attempt_number: number;
  credits_reserved: number;
  credits_charged: number;
  retry_count: number;
  max_retries: number;
  sim_duration_seconds: number;
  ad_script_summary: string | null;
  output_video_url: string | null;
  error_message: string | null;
  request_id: string | null;
  started_at: string | null;
  completed_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreditLedgerEntry {
  id: string;
  job_id: string | null;
  entry_type: string;
  attempt_number: number;
  amount: number;
  reserved_delta: number;
  balance_after: number;
  reserved_after: number;
  note: string;
  created_at: string;
}

// Always default to relative /api so production builds never hardcode localhost:8000.
const API_BASE = import.meta.env.VITE_API_BASE_URL || "/api";

async function apiRequest<T>(
  path: string,
  options: RequestInit = {},
  token?: string | null
): Promise<T> {
  const headers = new Headers(options.headers);
  if (!headers.has("Content-Type") && options.body) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const response = await fetch(`${API_BASE}${path}`, {
    ...options,
    headers,
  });

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    try {
      const payload = await response.json();
      if (payload?.detail) {
        message = typeof payload.detail === "string" ? payload.detail : JSON.stringify(payload.detail);
      }
    } catch {
      // Ignore parse failures on non-JSON error responses.
    }
    throw new Error(message);
  }

  return response.json() as Promise<T>;
}

export const api = {
  register(email: string, full_name: string, password: string) {
    return apiRequest<TokenResponse>("/auth/register", {
      method: "POST",
      body: JSON.stringify({ email, full_name, password }),
    });
  },
  login(email: string, password: string) {
    return apiRequest<TokenResponse>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
  },
  me(token: string) {
    return apiRequest<UserProfile>("/auth/me", {}, token);
  },
  listJobs(token: string) {
    return apiRequest<VideoJob[]>("/jobs", {}, token);
  },
  generateVideo(
    token: string,
    payload: {
      title: string;
      category: string;
      target_audience: string;
      description: string;
    },
    idempotencyKey: string
  ) {
    return apiRequest<{
      job_id: string;
      status: string;
      credits_reserved: number;
      attempt_number: number;
      message: string;
    }>(
      "/generate",
      {
        method: "POST",
        headers: { "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(payload),
      },
      token
    );
  },
  retryJob(token: string, jobId: string) {
    return apiRequest<{
      job_id: string;
      status: string;
      credits_reserved: number;
      attempt_number: number;
      message: string;
    }>(`/jobs/${jobId}/retry`, { method: "POST" }, token);
  },
  getLedger(token: string) {
    return apiRequest<CreditLedgerEntry[]>("/credits/ledger", {}, token);
  },
};
