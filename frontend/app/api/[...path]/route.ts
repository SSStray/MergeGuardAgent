import { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const DEFAULT_API_BASE = "http://127.0.0.1:8000";
const DEFAULT_PLATFORM_BASE = "http://127.0.0.1:8080";

const HOP_BY_HOP_REQUEST_HEADERS = new Set([
  "host",
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
  "accept-encoding"
]);

const HOP_BY_HOP_RESPONSE_HEADERS = new Set([
  "connection",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
  "content-encoding",
  "content-length"
]);

type RouteContext = {
  params: Promise<{ path: string[] }>;
};

function resolveUpstreamBase(segments: string[]): string | null {
  if (segments[0] === "internal") {
    return null;
  }
  if (segments[0] === "v1") {
    return (process.env.INTERNAL_PLATFORM_API_BASE_URL || DEFAULT_PLATFORM_BASE).replace(/\/+$/, "");
  }
  return (process.env.INTERNAL_API_BASE_URL || DEFAULT_API_BASE).replace(/\/+$/, "");
}

async function proxyRequest(request: NextRequest, context: RouteContext): Promise<Response> {
  const { path } = await context.params;
  const upstreamBase = resolveUpstreamBase(path);
  if (!upstreamBase) {
    return Response.json(
      { detail: "Internal review engine endpoints are not exposed via the frontend proxy." },
      { status: 403 }
    );
  }

  const baseUrl = new URL(upstreamBase);
  const targetUrl = new URL(`${request.nextUrl.pathname}${request.nextUrl.search}`, baseUrl);
  if (targetUrl.origin !== baseUrl.origin) {
    return Response.json({ detail: "Invalid proxy target path." }, { status: 400 });
  }

  const headers = new Headers();
  request.headers.forEach((value, key) => {
    if (!HOP_BY_HOP_REQUEST_HEADERS.has(key.toLowerCase())) {
      headers.set(key, value);
    }
  });
  headers.set("x-forwarded-host", request.headers.get("host") ?? "");
  headers.set("x-forwarded-proto", request.nextUrl.protocol.replace(/:$/, ""));

  const method = request.method.toUpperCase();
  const hasBody = method !== "GET" && method !== "HEAD";
  const init: RequestInit & { duplex?: "half" } = {
    method,
    headers,
    redirect: "manual"
  };

  if (hasBody && request.body) {
    init.body = request.body;
    init.duplex = "half";
  }

  let upstreamResponse: Response;
  try {
    upstreamResponse = await fetch(targetUrl, init);
  } catch {
    return Response.json({ detail: "Upstream service is unreachable." }, { status: 502 });
  }

  const responseHeaders = new Headers();
  upstreamResponse.headers.forEach((value, key) => {
    if (!HOP_BY_HOP_RESPONSE_HEADERS.has(key.toLowerCase())) {
      responseHeaders.append(key, value);
    }
  });

  const contentType = responseHeaders.get("content-type") ?? "";
  if (contentType.includes("text/event-stream")) {
    responseHeaders.set("cache-control", "no-cache, no-transform");
    responseHeaders.set("x-accel-buffering", "no");
  }

  return new Response(upstreamResponse.body, {
    status: upstreamResponse.status,
    statusText: upstreamResponse.statusText,
    headers: responseHeaders
  });
}

export const GET = proxyRequest;
export const POST = proxyRequest;
export const PUT = proxyRequest;
export const PATCH = proxyRequest;
export const DELETE = proxyRequest;
export const OPTIONS = proxyRequest;
export const HEAD = proxyRequest;
