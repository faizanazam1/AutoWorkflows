/**
 * The markup react-jsonschema-form emits, restyled with the app's primitives and tokens: labels,
 * plain inputs, selects, switches, nested objects. The editor's own widgets (Template, Expression,
 * Credential) live in widgets.tsx and are picked by the schema's markers.
 */
import {
  ADDITIONAL_PROPERTY_FLAG,
  ariaDescribedByIds,
  type BaseInputTemplateProps,
  canExpand,
  type FieldTemplateProps,
  getInputProps,
  type ObjectFieldTemplateProps,
  type WidgetProps,
} from "@rjsf/utils";
import { ChevronDown, Plus, X } from "lucide-react";
import { type ChangeEvent, useCallback } from "react";
import { Button } from "../../components/ui/button";
import { fieldClasses, Input, Label } from "../../components/ui/input";
import { Switch } from "../../components/ui/switch";
import { cn } from "../../lib/cn";

export function BaseInputTemplate(props: BaseInputTemplateProps) {
  const {
    id,
    value,
    readonly,
    disabled,
    onBlur,
    onFocus,
    onChange,
    onChangeOverride,
    options,
    schema,
    type,
    placeholder,
    rawErrors,
  } = props;
  const inputProps = getInputProps(schema, type, options);
  const numeric = inputProps.type === "number" || inputProps.type === "integer";
  const inputValue = numeric
    ? value || value === 0
      ? value
      : ""
    : value == null
      ? ""
      : value;
  const change = useCallback(
    ({ target }: ChangeEvent<HTMLInputElement>) =>
      onChange(target.value === "" ? options.emptyValue : target.value),
    [onChange, options],
  );
  return (
    <input
      id={id}
      name={id}
      className={cn(fieldClasses, "h-8")}
      readOnly={readonly}
      disabled={disabled}
      value={inputValue}
      placeholder={placeholder}
      aria-invalid={rawErrors && rawErrors.length > 0 ? true : undefined}
      {...inputProps}
      onChange={onChangeOverride || change}
      onBlur={({ target }) => onBlur(id, target.value)}
      onFocus={({ target }) => onFocus(id, target.value)}
      aria-describedby={ariaDescribedByIds(id)}
    />
  );
}

export function FieldTemplate(props: FieldTemplateProps) {
  const {
    id,
    label,
    required,
    children,
    errors,
    help,
    description,
    hidden,
    displayLabel,
    schema,
    onKeyChange,
    onDropPropertyClick,
    disabled,
    readonly,
  } = props;
  if (hidden) return <div className="hidden">{children}</div>;

  const body = (
    <div className="grid content-start gap-1.5">
      {displayLabel && label && (
        <Label htmlFor={id} className="flex items-center gap-1">
          {label}
          {required && (
            <span aria-hidden className="text-danger">
              *
            </span>
          )}
        </Label>
      )}
      {displayLabel && description}
      {children}
      {errors}
      {help}
    </div>
  );
  if (!(ADDITIONAL_PROPERTY_FLAG in schema)) return body;

  // A key/value entry of an open object (HTTP headers): the name, the value and a remove button.
  return (
    <div className="grid grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto] items-start gap-2">
      <Input
        id={`${id}-key`}
        aria-label={`Name of ${label}`}
        defaultValue={label}
        disabled={disabled || readonly}
        onBlur={({ target }) => onKeyChange(target.value)}
      />
      <div className="grid gap-1.5">
        {children}
        {errors}
      </div>
      <Button
        variant="ghost"
        size="icon"
        aria-label={`Remove ${label}`}
        disabled={disabled || readonly}
        onClick={onDropPropertyClick(label)}
      >
        <X />
      </Button>
    </div>
  );
}

export function ObjectFieldTemplate(props: ObjectFieldTemplateProps) {
  const {
    title,
    description,
    properties,
    idSchema,
    schema,
    uiSchema,
    formData,
    onAddClick,
    disabled,
    readonly,
  } = props;
  const nested = idSchema.$id !== "root";
  return (
    <fieldset
      className={cn(
        "grid gap-4",
        nested && "rounded-lg border border-border bg-muted/20 p-3",
      )}
    >
      {nested && title && (
        <legend className="px-1 text-xs font-medium text-muted-foreground">
          {title}
        </legend>
      )}
      {description}
      {properties.map((property) => (
        <div key={property.name}>{property.content}</div>
      ))}
      {canExpand(schema, uiSchema, formData) && (
        <Button
          variant="outline"
          size="sm"
          className="justify-self-start"
          disabled={disabled || readonly}
          onClick={onAddClick(schema)}
        >
          <Plus /> Add {title ? title.toLowerCase().replace(/s$/, "") : "entry"}
        </Button>
      )}
    </fieldset>
  );
}

export function SelectWidget(props: WidgetProps) {
  const {
    id,
    value,
    disabled,
    readonly,
    options,
    onChange,
    onBlur,
    onFocus,
    placeholder,
  } = props;
  const choices = (options.enumOptions ?? []) as {
    value: unknown;
    label: string;
  }[];
  const selected = choices.findIndex((choice) => choice.value === value);
  return (
    <div className="relative">
      <select
        id={id}
        className={cn(fieldClasses, "h-8 appearance-none pr-8")}
        disabled={disabled || readonly}
        value={selected === -1 ? "" : String(selected)}
        onChange={(event) => {
          const index = event.target.value;
          onChange(index === "" ? undefined : choices[Number(index)]?.value);
        }}
        onBlur={() => onBlur(id, value)}
        onFocus={() => onFocus(id, value)}
      >
        <option value="">{placeholder || "Choose..."}</option>
        {choices.map((choice, index) => (
          <option key={String(choice.value)} value={String(index)}>
            {choice.label}
          </option>
        ))}
      </select>
      <ChevronDown className="pointer-events-none absolute top-1/2 right-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
    </div>
  );
}

export function CheckboxWidget(props: WidgetProps) {
  const { id, value, disabled, readonly, label, onChange } = props;
  return (
    <div className="flex items-center justify-between gap-3 rounded-md border border-border bg-muted/20 px-3 py-2">
      <label htmlFor={id} className="text-sm">
        {label}
      </label>
      <Switch
        id={id}
        checked={value === true}
        disabled={disabled || readonly}
        onCheckedChange={(checked) => onChange(checked)}
      />
    </div>
  );
}
