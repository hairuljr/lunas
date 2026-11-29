import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import createClient from "openapi-fetch";

import type { paths } from "./schema";
import type { Answer, QueueItem } from "../types";

// Same origin: Vite proxies /api in development; `lunas serve` serves both in production.
const api = createClient<paths>({ baseUrl: "" });

const QUEUE = ["queue"] as const;

export function useQueue() {
  return useQuery({
    queryKey: QUEUE,
    queryFn: async () => {
      const { data, error } = await api.GET("/api/queue");
      if (error) throw new Error("The queue could not be loaded.");
      return data;
    },
  });
}

/** A person's answer: to an invoice waiting for approval, or to one the checks held. The
 * server's result replaces the cached item. */
export function useAnswer() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: async (input: { id: string; decision: Answer; approver: string; note?: string }) => {
      const { data, error, response } = await api.POST("/api/answers/{thread_id}", {
        params: { path: { thread_id: input.id } },
        body: { decision: input.decision, approver: input.approver, note: input.note ?? "" },
      });
      if (error) {
        throw new Error(
          response.status === 409
            ? "This invoice cannot take that answer now: someone may have answered it. The queue has been refreshed."
            : "The answer was not saved. Try again; nothing was paid.",
        );
      }
      return data;
    },
    onSuccess: (item: QueueItem) =>
      client.setQueryData<QueueItem[]>(QUEUE, (items) => items?.map((i) => (i.id === item.id ? item : i))),
    onError: () => client.invalidateQueries({ queryKey: QUEUE }),
  });
}
