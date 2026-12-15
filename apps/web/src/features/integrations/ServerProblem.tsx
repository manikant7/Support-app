import { ApiError } from "../../api";
import { Alert, ErrorAlert } from "../../components/ui";

/** Explains a failed request in the server's own words, if it says what is wrong with the settings. */
export function ServerProblem({ error }: { error: Error | null }) {
  if (error instanceof ApiError && error.detail && [409, 422].includes(error.status)) {
    return <Alert>{error.detail.charAt(0).toUpperCase() + error.detail.slice(1)}.</Alert>;
  }
  return <ErrorAlert error={error} />;
}
