import { forward } from "@/lib/proxy";

export const dynamic = "force-dynamic";

function handle(request: Request): Promise<Response> {
  return forward(request, process.env.DOCFLOW_API_URL ?? "http://127.0.0.1:8000");
}

export { handle as DELETE, handle as GET, handle as PATCH, handle as POST, handle as PUT };
