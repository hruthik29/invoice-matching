import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { ApiError } from "./api";
import { App } from "./App";
import "./style.css";

const client: QueryClient = new QueryClient({
  defaultOptions: { queries: { retry: (n, error) => !(error instanceof ApiError) && n < 2, staleTime: 2000 } },
  queryCache: new QueryCache({
    // Signed out in another tab, or the session ran out.
    onError: (error, query) => {
      if (error instanceof ApiError && error.status === 401 && query.queryKey[0] !== "me") {
        void client.resetQueries({ queryKey: ["me"] });
      }
    },
  }),
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
