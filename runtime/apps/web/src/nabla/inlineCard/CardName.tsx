import { ChevronRightIcon, XIcon } from "lucide-react";
import { useState } from "react";

import { Button } from "../../components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogHeader,
  DialogPanel,
  DialogPopup,
  DialogTitle,
  DialogTrigger,
} from "../../components/ui/dialog";
import { Tooltip, TooltipPopup, TooltipTrigger } from "../../components/ui/tooltip";
import { cn } from "../../lib/utils";
import { onlyWhenCut } from "../onlyWhenCut";
import { cardText, reviewText } from "./inlineCard.logic";
import { useInlineCardCopy } from "./inlineCardCopy";

const NAME = {
  agent: "text-lg font-medium",
  head: "text-base font-medium",
  line: "text-sm font-normal",
};

/** The name of a part may take two lines, and the name of a card one. */
const cut = (size: keyof typeof NAME) =>
  size === "line" ? "line-clamp-2 wrap-anywhere" : "truncate";

export interface InlineCardText {
  readonly title: string;
  readonly text: string | ReadonlyArray<string>;
}

/** A card's name, or a part's. It opens a window with every text the decision covers. */
export function CardName({
  title,
  target,
  note,
  about,
  wrap = false,
  details,
  size,
}: {
  readonly title: string;
  /** The name where another card here has the same one: with what it makes. */
  readonly target: string;
  readonly note?: string | undefined;
  /** What a part does, which the person reads when they point at it. */
  readonly about?: string | undefined;
  readonly wrap?: boolean;
  readonly details?: ReadonlyArray<InlineCardText> | undefined;
  /** An agent's name beside its face, another name at the top of a card, or one on a line of it. */
  readonly size: keyof typeof NAME;
}) {
  const copy = useInlineCardCopy();
  const [dialogOpen, setDialogOpen] = useState(false);
  if (!details?.length) {
    return (
      <Tooltip onOpenChange={about ? undefined : onlyWhenCut}>
        <TooltipTrigger
          render={<p className={cn(wrap ? "wrap-anywhere" : cut(size), NAME[size])} />}
        >
          {title}
        </TooltipTrigger>
        <TooltipPopup className="max-w-72">{about || title}</TooltipPopup>
      </Tooltip>
    );
  }
  return (
    <Dialog open={dialogOpen} onOpenChange={setDialogOpen}>
      <DialogTrigger
        aria-label={`${target} · ${copy.details}`}
        render={
          <Button
            variant="ghost"
            size={wrap ? "sm-multiline" : "sm"}
            className="-ml-3 max-w-[calc(100%+--spacing(3))] self-start"
          />
        }
      >
        <Tooltip disabled={dialogOpen} onOpenChange={onlyWhenCut}>
          <TooltipTrigger
            render={
              <span
                className={cn("min-w-0", wrap ? "text-left wrap-anywhere" : "truncate", NAME[size])}
              />
            }
          >
            {title}
          </TooltipTrigger>
          <TooltipPopup side="top" className="max-w-72">
            {target}
          </TooltipPopup>
        </Tooltip>
        <ChevronRightIcon aria-hidden className="size-3.5 shrink-0 opacity-60" />
      </DialogTrigger>
      <DialogPopup showCloseButton={false}>
        <DialogHeader>
          <DialogTitle className="mr-6 wrap-anywhere">{target}</DialogTitle>
        </DialogHeader>
        <DialogClose
          aria-label={copy.close}
          className="absolute end-2 top-2"
          render={<Button size="icon" variant="ghost" />}
        >
          <XIcon aria-hidden />
        </DialogClose>
        <DialogPanel>
          <div className="flex min-w-0 flex-col gap-4">
            {note ? <p className="text-sm text-muted-foreground">{note}</p> : null}
            {details.map(({ title: heading, text }) => (
              <section key={`${heading}\n${text}`} className="flex flex-col gap-1">
                <h3 className="text-sm font-medium wrap-anywhere">
                  {cardText(heading, copy.hidden)}
                </h3>
                <p className="text-sm wrap-anywhere whitespace-pre-wrap text-muted-foreground">
                  {(typeof text === "string" ? [text] : text)
                    .map((line) => reviewText(line, copy.hidden))
                    .join("\n")}
                </p>
              </section>
            ))}
          </div>
        </DialogPanel>
      </DialogPopup>
    </Dialog>
  );
}
