import { ApiError, NetworkError } from "../api/client";

export function describeError(error: unknown): string {
  if (error instanceof NetworkError || error instanceof ApiError) return error.message;
  return "Something went wrong.";
}

export function ErrorMessage({ error }: { error: unknown }) {
  if (!error) return null;
  return <p role="alert">{describeError(error)}</p>;
}
