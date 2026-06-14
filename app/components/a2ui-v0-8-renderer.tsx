"use client";

import type { ReactActivityMessageRenderer } from "@copilotkit/react-core/v2";
import { z } from "zod";

type A2UIDataEntry = {
  key: string;
  valueString?: string;
  valueNumber?: number;
  valueBoolean?: boolean;
  valueMap?: A2UIDataEntry[];
};

type DynamicValue = {
  literalString?: string;
  literalNumber?: number;
  literalBoolean?: boolean;
  path?: string;
};

type ComponentNode = {
  id?: string;
  weight?: number;
  component?: Record<string, Record<string, unknown>>;
};

type A2UIOperation = {
  beginRendering?: { surfaceId?: string; root?: string };
  surfaceUpdate?: {
    surfaceId?: string;
    components?: ComponentNode[];
  };
  dataModelUpdate?: {
    surfaceId?: string;
    contents?: A2UIDataEntry[];
  };
};

type DataModel = Record<string, unknown>;

function getOperations(content: unknown): A2UIOperation[] {
  if (!content || typeof content !== "object") {
    return [];
  }

  const payload = content as {
    a2ui_operations?: A2UIOperation[] | Record<string, A2UIOperation>;
    operations?: A2UIOperation[] | Record<string, A2UIOperation>;
  };

  const operations = payload.a2ui_operations ?? payload.operations;
  if (Array.isArray(operations)) {
    return operations;
  }

  if (!operations || typeof operations !== "object") {
    return [];
  }

  if (
    "beginRendering" in operations ||
    "surfaceUpdate" in operations ||
    "dataModelUpdate" in operations
  ) {
    return [operations as A2UIOperation];
  }

  return Object.values(operations).filter(
    (operation): operation is A2UIOperation =>
      !!operation && typeof operation === "object",
  );
}

function dataEntryValue(entry: A2UIDataEntry): unknown {
  if ("valueString" in entry) {
    return entry.valueString ?? "";
  }
  if ("valueNumber" in entry) {
    return entry.valueNumber;
  }
  if ("valueBoolean" in entry) {
    return entry.valueBoolean;
  }
  if ("valueMap" in entry) {
    const values = entry.valueMap ?? [];
    const allItems = values.every((item) => /^item\d+$/i.test(item.key));
    if (allItems) {
      return values
        .slice()
        .sort((a, b) => a.key.localeCompare(b.key, undefined, { numeric: true }))
        .map((item) => dataEntriesToObject(item.valueMap));
    }
    return dataEntriesToObject(values);
  }
  return "";
}

function dataEntriesToObject(entries: A2UIDataEntry[] = []): DataModel {
  return Object.fromEntries(entries.map((entry) => [entry.key, dataEntryValue(entry)]));
}

function buildDataModel(operations: A2UIOperation[]): DataModel {
  const dataModel: DataModel = {};
  for (const operation of operations) {
    const contents = operation.dataModelUpdate?.contents;
    if (contents) {
      Object.assign(dataModel, dataEntriesToObject(contents));
    }
  }
  return dataModel;
}

function getComponents(operations: A2UIOperation[]): Map<string, ComponentNode> {
  const components = new Map<string, ComponentNode>();
  for (const operation of operations) {
    for (const component of operation.surfaceUpdate?.components ?? []) {
      if (component.id) {
        components.set(component.id, component);
      }
    }
  }
  return components;
}

function getRootId(operations: A2UIOperation[]): string | undefined {
  for (const operation of operations) {
    if (operation.beginRendering?.root) {
      return operation.beginRendering.root;
    }
  }
  return operations
    .flatMap((operation) => operation.surfaceUpdate?.components ?? [])
    .at(0)?.id;
}

function resolvePath(path: string | undefined, data: unknown): unknown {
  if (!path) {
    return "";
  }

  const parts = path.replace(/^\//, "").split("/").filter(Boolean);
  let value = data;
  for (const part of parts) {
    if (Array.isArray(value)) {
      value = value[Number(part)];
    } else if (value && typeof value === "object") {
      value = (value as Record<string, unknown>)[part];
    } else {
      return "";
    }
  }
  return value ?? "";
}

function resolveDynamicValue(value: unknown, data: unknown): unknown {
  if (!value || typeof value !== "object") {
    return value ?? "";
  }

  const dynamic = value as DynamicValue;
  if ("literalString" in dynamic) {
    return dynamic.literalString ?? "";
  }
  if ("literalNumber" in dynamic) {
    return dynamic.literalNumber ?? "";
  }
  if ("literalBoolean" in dynamic) {
    return dynamic.literalBoolean ?? "";
  }
  if ("path" in dynamic) {
    return resolvePath(dynamic.path, data);
  }
  return "";
}

function textFromChild(
  childId: unknown,
  components: Map<string, ComponentNode>,
  data: unknown,
): string {
  if (typeof childId !== "string") {
    return "";
  }
  const child = components.get(childId);
  const entry = child?.component ? Object.entries(child.component)[0] : undefined;
  if (entry?.[0] !== "Text") {
    return childId;
  }
  return String(resolveDynamicValue(entry[1]?.text, data));
}

function childIds(props: Record<string, unknown>): string[] {
  const children = props.children;
  if (!children || typeof children !== "object") {
    return [];
  }
  const explicitList = (children as { explicitList?: unknown }).explicitList;
  return Array.isArray(explicitList)
    ? explicitList.filter((child): child is string => typeof child === "string")
    : [];
}

function templateInfo(props: Record<string, unknown>):
  | { componentId: string; path: string }
  | null {
  const children = props.children;
  if (!children || typeof children !== "object") {
    return null;
  }
  const template = (children as { template?: unknown }).template;
  if (!template || typeof template !== "object") {
    return null;
  }
  const { componentId, dataBinding } = template as {
    componentId?: unknown;
    dataBinding?: unknown;
  };
  return typeof componentId === "string" && typeof dataBinding === "string"
    ? { componentId, path: dataBinding }
    : null;
}

function renderComponent(
  id: string | undefined,
  components: Map<string, ComponentNode>,
  data: unknown,
): React.ReactNode {
  if (!id) {
    return null;
  }

  const node = components.get(id);
  const entry = node?.component ? Object.entries(node.component)[0] : undefined;
  if (!node || !entry) {
    return (
      <div className="rounded border border-dashed border-gray-300 p-2 text-xs text-gray-500">
        未找到组件：{id}
      </div>
    );
  }

  const [type, props] = entry;
  const componentProps = props ?? {};

  if (type === "Text") {
    const text = String(resolveDynamicValue(componentProps.text, data));
    const variant = componentProps.usageHint;
    const className =
      variant === "h1"
        ? "text-xl font-semibold text-gray-950"
        : variant === "h2"
          ? "text-lg font-semibold text-gray-950"
          : variant === "h3"
            ? "text-base font-semibold text-gray-900"
            : variant === "caption"
              ? "text-xs text-gray-500"
              : "text-sm text-gray-700";
    return <p className={className}>{text}</p>;
  }

  if (type === "Column") {
    return (
      <div className="flex flex-col gap-3">
        {childIds(componentProps).map((childId) => (
          <div key={childId}>{renderComponent(childId, components, data)}</div>
        ))}
      </div>
    );
  }

  if (type === "Row") {
    return (
      <div className="flex flex-col gap-3 sm:flex-row">
        {childIds(componentProps).map((childId) => (
          <div key={childId} className="min-w-0 flex-1">
            {renderComponent(childId, components, data)}
          </div>
        ))}
      </div>
    );
  }

  if (type === "Card") {
    const child = componentProps.child;
    return (
      <div className="rounded-lg border border-gray-200 bg-white p-4 shadow-sm">
        {renderComponent(typeof child === "string" ? child : undefined, components, data)}
      </div>
    );
  }

  if (type === "List") {
    const template = templateInfo(componentProps);
    const items = template ? resolvePath(template.path, data) : [];
    if (!template || !Array.isArray(items)) {
      return <div className="text-sm text-gray-500">空列表</div>;
    }
    return (
      <div className="flex flex-col gap-3">
        {items.map((item, index) => (
          <div key={index}>{renderComponent(template.componentId, components, item)}</div>
        ))}
      </div>
    );
  }

  if (type === "Button") {
    const child = componentProps.child;
    const label = textFromChild(child, components, data) || "按钮";
    const primary = componentProps.primary === true;
    return (
      <button
        type="button"
        className={
          primary
            ? "inline-flex h-9 items-center rounded-md bg-blue-600 px-3 text-sm font-medium text-white"
            : "inline-flex h-9 items-center rounded-md border border-gray-200 px-3 text-sm font-medium text-gray-700"
        }
      >
        {label}
      </button>
    );
  }

  if (type === "TextField") {
    const label = String(resolveDynamicValue(componentProps.label, data));
    const value = String(resolveDynamicValue(componentProps.text, data));
    return (
      <label className="flex flex-col gap-1 text-sm text-gray-700">
        {label}
        <input
          className="h-9 rounded-md border border-gray-200 px-3 text-sm"
          defaultValue={value}
        />
      </label>
    );
  }

  if (type === "DateTimeInput") {
    const label = String(resolveDynamicValue(componentProps.label, data));
    const value = String(resolveDynamicValue(componentProps.value, data));
    return (
      <label className="flex flex-col gap-1 text-sm text-gray-700">
        {label}
        <input
          type="datetime-local"
          className="h-9 rounded-md border border-gray-200 px-3 text-sm"
          defaultValue={value}
        />
      </label>
    );
  }

  if (type === "Divider") {
    return <hr className="border-gray-200" />;
  }

  if (type === "Image") {
    const url = String(resolveDynamicValue(componentProps.url, data));
    return url ? (
      <img src={url} alt="" className="max-h-56 w-full rounded-md object-cover" />
    ) : null;
  }

  return (
    <pre className="overflow-auto rounded-md bg-gray-50 p-3 text-xs text-gray-600">
      {JSON.stringify({ id, type, props: componentProps }, null, 2)}
    </pre>
  );
}

function A2UIV08Surface({ content }: { content: unknown }) {
  const operations = getOperations(content);
  const components = getComponents(operations);
  const dataModel = buildDataModel(operations);
  const rootId = getRootId(operations);

  if (!operations.length) {
    return (
      <div className="rounded-lg border border-gray-200 bg-gray-50 px-4 py-3 text-sm text-gray-500">
        正在生成 A2UI...
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4 py-4">
      {renderComponent(rootId, components, dataModel)}
    </div>
  );
}

export const a2uiV08Renderer: ReactActivityMessageRenderer<unknown> = {
  activityType: "a2ui-surface",
  content: z.unknown(),
  render: ({ content }) => <A2UIV08Surface content={content} />,
};
