import { getTemplate, type WidgetProps } from '@rjsf/utils';
import { MESSAGES } from '@/shared/messages';
import { Input } from '@/shared/ui/input';

/** The browser picker and the exact hex input share the form value, including in page overrides. */
export function ColourSampleWidget(props: WidgetProps): React.JSX.Element {
  const { value, label, schema, options, registry, onChange, disabled, readonly } = props;
  const BaseInput = getTemplate('BaseInputTemplate', registry, options);
  // A partial hex code belongs in the text field only. Let the form validate it before saving.
  const valid =
    typeof value === 'string' && schema.pattern && new RegExp(schema.pattern).test(value);
  return (
    <div className="flex items-center gap-2">
      <Input
        type="color"
        className="w-12 shrink-0 cursor-pointer p-1"
        aria-label={MESSAGES.processing.steps.colourPicker(label)}
        disabled={disabled || readonly}
        value={valid ? value : typeof schema.default === 'string' ? schema.default : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      <div className="min-w-0 flex-1">
        <BaseInput {...props} type="text" options={{ ...options, emptyValue: '' }} />
      </div>
    </div>
  );
}
