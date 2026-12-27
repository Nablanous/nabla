import * as Predicate from "effect/Predicate";

const MAX_ISSUES = 5;

const isPlainObject = (value: unknown): value is Readonly<Record<string, unknown>> =>
  Predicate.isObject(value) && !Array.isArray(value);

const matchesType = (type: unknown, value: unknown): boolean => {
  switch (type) {
    case "string":
      return typeof value === "string";
    case "number":
      return typeof value === "number" && Number.isFinite(value);
    case "integer":
      return Number.isInteger(value);
    case "boolean":
      return typeof value === "boolean";
    case "object":
      return isPlainObject(value);
    case "array":
      return Array.isArray(value);
    case "null":
      return value === null;
    default:
      return true;
  }
};

/**
 * The minimal JSON Schema check run before a tool executes: required keys, `type`, and `enum`,
 * through nested `properties` and `items`. Anything else in the schema is the server's to enforce.
 */
/** The top-level keys a tool's schema requires. */
export const requiredKeys = (schema: unknown): ReadonlyArray<string> =>
  isPlainObject(schema) && Array.isArray(schema.required)
    ? schema.required.filter((key): key is string => typeof key === "string")
    : [];

export const checkToolArguments = (schema: unknown, value: unknown): ReadonlyArray<string> => {
  const issues: Array<string> = [];
  const visit = (node: unknown, current: unknown, path: string): void => {
    if (issues.length >= MAX_ISSUES || !isPlainObject(node)) return;
    const types = Array.isArray(node.type) ? node.type : node.type === undefined ? [] : [node.type];
    if (types.length > 0 && !types.some((type) => matchesType(type, current))) {
      issues.push(`${path}: expected ${types.join(" or ")}`);
      return;
    }
    if (
      Array.isArray(node.enum) &&
      !node.enum.some((option) => JSON.stringify(option) === JSON.stringify(current))
    ) {
      issues.push(
        `${path}: expected one of ${node.enum.map((option) => JSON.stringify(option)).join(", ")}`,
      );
      return;
    }
    if (isPlainObject(current)) {
      // Own keys only: `toString` or `constructor` are not arguments the model sent.
      if (Array.isArray(node.required)) {
        for (const key of node.required) {
          if (typeof key === "string" && !Object.hasOwn(current, key)) {
            issues.push(`${path}.${key}: required`);
          }
        }
      }
      const properties = node.properties;
      if (isPlainObject(properties)) {
        for (const [key, child] of Object.entries(current)) {
          if (Object.hasOwn(properties, key)) visit(properties[key], child, `${path}.${key}`);
        }
      }
    } else if (Array.isArray(current)) {
      current.forEach((item, index) => visit(node.items, item, `${path}[${index}]`));
    }
  };
  visit(schema, value, "arguments");
  return issues.slice(0, MAX_ISSUES);
};
