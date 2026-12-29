export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const endpoint = process.env.ORBITAL_FORECAST_API_URL ?? process.env.ORBITAL_SUBNET_API_URL;
  const headers = new Headers({ "Cache-Control": "private, no-store" });
  if (!endpoint) return Response.json({ detail: "Forecast payments are unavailable" }, { status: 503, headers });
  const statusOnly = new URL(request.url).searchParams.get("status") === "1";
  const proof = request.headers.get("PAYMENT-SIGNATURE");
  if (proof && proof.length > 4096) return Response.json({ detail: "Invalid payment proof" }, { status: 400, headers });
  try {
    const response = await fetch(new URL(statusOnly ? "/v1/forecast/status" : "/v1/forecast", endpoint), {
      cache: "no-store",
      headers: proof && !statusOnly ? { "PAYMENT-SIGNATURE": proof } : {},
      redirect: "error",
      signal: AbortSignal.timeout(20_000),
    });
    headers.set("Content-Type", "application/json");
    for (const name of ["PAYMENT-REQUIRED", "PAYMENT-RESPONSE"]) {
      const value = response.headers.get(name);
      if (value) headers.set(name, value);
    }
    return new Response(response.body, { status: response.status, headers });
  } catch {
    return Response.json({ detail: "Forecast service is temporarily unavailable" }, { status: 503, headers });
  }
}
