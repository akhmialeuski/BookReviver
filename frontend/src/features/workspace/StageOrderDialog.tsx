import { ArrowDownIcon, ArrowUpIcon } from 'lucide-react';
import { useState } from 'react';
import type { OrderRuleKind, Stage, StageOrderIssueSchema } from '@/api';
import { useChangeStageOrder, useProcessors, useStageOrder } from '@/features/processing/queries';
import { describeError } from '@/shared/http/problem';
import { cn } from '@/shared/lib/utils';
import { MESSAGES } from '@/shared/messages';
import { Alert, AlertDescription } from '@/shared/ui/alert';
import { Button } from '@/shared/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/shared/ui/dialog';
import { ErrorAlert } from '@/shared/ui/error-alert';

/**
 * The window that puts Layout, Background and Cleanup of a book in another order after Geometry.
 *
 * The order is moved a stage at a time and saved as a whole. The server judges it against the steps of the recipes of
 * the book: an order a step cannot work in is refused with the reason of its processor, which the error box shows until
 * the order is moved again, and one a step only usually avoids is kept and listed under the order with the reason. A
 * saved order that breaks no rule closes the window.
 *
 * Each step is named with the kinds of page whose recipes hold it so, since the order is judged by the recipes of every
 * kind. The steps the order the book keeps puts off their place are listed in two groups. A step usually avoids such an order,
 * which is a warning. A step that cannot work in it got there by a change of its settings after the order was saved,
 * since the server refuses to save such an order, and is listed apart in red.
 */

const labels = MESSAGES.workspace.stageOrder;

/** Give an order with the stage at one place swapped with the stage next to it. */
function swapped(order: readonly Stage[], index: number, other: number): Stage[] {
  const next = [...order];
  [next[index], next[other]] = [next[other] as Stage, next[index] as Stage];
  return next;
}

function IssueLine({ issue }: { issue: StageOrderIssueSchema }): React.JSX.Element {
  const processors = useProcessors();
  const title =
    processors.data?.find((entry) => entry.key === issue.processor_key)?.title ??
    issue.processor_key;
  const names = MESSAGES.stages.names;
  const kinds = issue.kinds.map((kind) => MESSAGES.processing.recipe.kinds[kind]);

  return (
    <li data-testid="stage-order-issue" data-kind={issue.kind}>
      {labels.issue(title, names[issue.stage], names[issue.other_stage], kinds, issue.reason)}
    </li>
  );
}

// The kinds of rule in the order their groups are listed in, the steps that cannot work first
const KINDS: readonly OrderRuleKind[] = ['required', 'usual'];

function IssueGroup({
  kind,
  issues,
}: {
  kind: OrderRuleKind;
  issues: readonly StageOrderIssueSchema[];
}): React.JSX.Element | null {
  if (issues.length === 0) {
    return null;
  }

  return (
    <Alert
      className={cn(
        kind === 'required'
          ? 'border-destructive text-destructive'
          : 'border-status-attention text-status-attention',
      )}
      data-testid={`stage-order-issues-${kind}`}
    >
      <AlertDescription>
        <p className="font-medium">{labels.issues[kind]}</p>
        <ul className="list-disc pl-4">
          {issues.map((issue) => (
            <IssueLine
              key={`${issue.processor_key}:${issue.other_stage}:${issue.reason}`}
              issue={issue}
            />
          ))}
        </ul>
      </AlertDescription>
    </Alert>
  );
}

export function StageOrderDialog({
  bookId,
  open,
  onOpenChange,
}: {
  bookId: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}): React.JSX.Element {
  const order = useStageOrder(bookId, open);
  const change = useChangeStageOrder(bookId);
  // The order moved in the window and not saved yet, or null while it is the one the book keeps
  const [draft, setDraft] = useState<Stage[] | null>(null);

  const saved = order.data?.image ?? [];
  const shown = draft ?? saved;
  const moved = draft?.some((stage, index) => stage !== saved[index]) === true;

  const names = MESSAGES.stages.names;
  const issues = order.data?.issues ?? [];

  // A refusal is of the order that was sent, so it goes once the order is moved again
  const move = (index: number, other: number): void => {
    setDraft(swapped(shown, index, other));
    change.reset();
  };

  const setOpen = (next: boolean): void => {
    onOpenChange(next);
    setDraft(null);
    change.reset();
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent data-testid="stage-order-dialog">
        <DialogHeader>
          <DialogTitle>{labels.title}</DialogTitle>
          <DialogDescription>{labels.description}</DialogDescription>
        </DialogHeader>
        {order.error === null ? null : <ErrorAlert message={describeError(order.error)} />}
        <ol aria-label={labels.list} className="grid gap-1" data-testid="stage-order-list">
          {shown.map((stage, index) => (
            <li
              key={stage}
              className="flex items-center gap-2 rounded-md border px-3 py-1.5 text-sm"
              data-testid={`stage-order-${stage}`}
            >
              <span className="flex-1">{names[stage]}</span>
              <Button
                variant="ghost"
                size="icon"
                aria-label={labels.up(names[stage])}
                disabled={index === 0}
                data-testid={`stage-order-up-${stage}`}
                onClick={() => move(index, index - 1)}
              >
                <ArrowUpIcon />
              </Button>
              <Button
                variant="ghost"
                size="icon"
                aria-label={labels.down(names[stage])}
                disabled={index === shown.length - 1}
                data-testid={`stage-order-down-${stage}`}
                onClick={() => move(index, index + 1)}
              >
                <ArrowDownIcon />
              </Button>
            </li>
          ))}
        </ol>
        {KINDS.map((kind) => (
          <IssueGroup
            key={kind}
            kind={kind}
            issues={issues.filter((issue) => issue.kind === kind)}
          />
        ))}
        {change.error === null ? null : <ErrorAlert message={describeError(change.error)} />}
        <DialogFooter>
          <Button variant="outline" onClick={() => setOpen(false)}>
            {labels.done}
          </Button>
          <Button
            disabled={!moved || change.isPending}
            data-testid="stage-order-save"
            onClick={() =>
              change.mutate(
                { path: { book_id: bookId }, body: { image: shown } },
                {
                  onSuccess: (kept) => {
                    if (kept.issues.length === 0) {
                      setOpen(false);
                    } else {
                      setDraft(null);
                    }
                  },
                },
              )
            }
          >
            {change.isPending ? labels.working : labels.save}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
