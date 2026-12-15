import { QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider, type RouterHistory } from "@tanstack/react-router";
import { makeQueryClient } from "./api";
import { makeRouter } from "./router";

/** The whole application. Tests pass a history to start at a certain address. */
export function makeApp(history?: RouterHistory) {
  const queryClient = makeQueryClient(() => {
    void router.navigate({
      to: "/login",
      search: { return_to: router.state.location.href },
    });
  });
  const router = makeRouter(queryClient, history);
  return (
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  );
}
