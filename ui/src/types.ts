// Generated from the API's OpenAPI schema (`npm run api:schema`); never edited by hand.
import type { components } from "./api/schema";

type Schemas = components["schemas"];
export type QueueItem = Schemas["QueueItem"];
export type Issue = Schemas["Issue"];
export type Line = Schemas["Line"];
export type Decision = QueueItem["decision"];
export type Answer = Schemas["AnswerRequest"]["decision"];
export type Action = Schemas["Action"];
export type Owner = NonNullable<QueueItem["next_owner"]>;
export type HeldGroup = NonNullable<QueueItem["held_group"]>;
