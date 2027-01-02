import type {
  BlankFill,
  ContentSource,
  ContentType,
  ContributorRole,
  EditionFormat,
  FigureState,
  FileType,
  IdentifierScheme,
  ImagePolicy,
  JobKind,
  JobState,
  LabelStyle,
  ModelState,
  NumberDisplay,
  OrderRuleKind,
  Orthography,
  PageKind,
  PageStageStatus,
  RecipeKind,
  RejectionReason,
  ReviewReason,
  RightsStatus,
  Script,
  Stage,
  StageStatus,
  StaleReason,
  StepFlag,
  ValueScope,
  VersionOrigin,
} from '@/api';
import type { Problem } from '@/features/about/fields';
import type { Section } from '@/features/about/sections';
import type { SuggestedField } from '@/features/about/suggestion';
import type { OAuthFailure } from '@/features/auth/oauth';
import type { ContentMark } from '@/features/processing/content';
import type { PageFilter } from '@/features/processing/stageParams';
import type { TimelineFilter } from '@/features/processing/timeline';
import type { FileProblem } from '@/features/profiles/profileFile';
import type { RoadmapKey } from '@/features/stages/roadmap';
import type { Phase } from '@/features/stages/stages';
import { ProblemCode } from '@/shared/http/codes';
import { pluralize } from '@/shared/lib/format';

/** The names of the reasons a page asks for a look at a step, which the filter of the strip and the counts both use. */
const STEP_FLAG_NAMES = {
  unsure: 'Step unsure',
  unusual: 'Differs from the book',
  'by-hand': 'Set by hand',
  skipped: 'Skipped: a leaf the program drew',
} satisfies Record<StepFlag, string>;

/** The name of the button that adds a step to a recipe, and what it says of itself. */
const ADD_STEP = 'Add a step';
const ADD_STEP_HINT = 'A step can be added more than once, each with its own settings.';

/**
 * Every text the interface shows, in one place.
 *
 * Components import from here and never hold a user-facing string of their own, so wording is reviewed and
 * changed in one file and a later translation has a single source. Text that depends on a number is a function.
 */
export const MESSAGES = {
  app: {
    name: 'BookReviver',
    notFound: 'This page does not exist.',
    backHome: 'Back to your books',
  },
  common: {
    close: 'Close',
    cancel: 'Cancel',
    loading: 'Loading…',
    retry: 'Try again',
    previous: 'Previous',
    next: 'Next',
    pageOf: (page: number, pages: number) => `Page ${page} of ${pages}`,
  },
  problems: {
    network: 'The server cannot be reached. Check your connection and try again.',
    unknown: 'Something went wrong. Try again in a moment.',
    unauthorized: 'Your session has ended. Sign in again.',
    forbidden: 'You are not allowed to do this.',
    notFound: 'This item does not exist or was deleted.',
    conflict: 'This cannot be done right now. Try again in a moment.',
    tooLarge: 'The upload is larger than the server accepts.',
    busy: 'The server is busy with this right now. Try again in a moment.',
    invalidInput: 'Some of the values are not valid.',
    // The wording of a code the account routes send in the detail of a problem
    codes: {
      [ProblemCode.LoginBadCredentials]: 'The email address or the password is wrong.',
      [ProblemCode.LoginUserNotVerified]:
        'This address is not confirmed yet. Follow the link in the message we sent you.',
      [ProblemCode.VerifyBadToken]: 'This confirmation link is not valid or has expired.',
      [ProblemCode.VerifyAlreadyVerified]: 'This address is already confirmed. You can sign in.',
      [ProblemCode.ResetBadToken]:
        'This reset link is not valid or has expired. Ask for a new one.',
    } as Readonly<Record<string, string>>,
  },
  auth: {
    signIn: {
      title: 'Sign in',
      description: 'Use the email address and password of your account.',
      submit: 'Sign in',
      submitting: 'Signing in…',
      noAccount: 'No account yet?',
      register: 'Create one',
      forgotPassword: 'Forgot password?',
      resend: 'Send a new confirmation link',
      resent: 'If this address has an account, a new confirmation link is on its way.',
    },
    register: {
      title: 'Create an account',
      description: 'Your books stay private to your account.',
      submit: 'Create account',
      submitting: 'Creating…',
      hasAccount: 'Already have an account?',
      signIn: 'Sign in',
      passwordHint: 'At least 12 characters, and not your email address.',
      doneTitle: 'Check your mail',
      doneText:
        'If this address can be registered, we have sent a link to confirm it. Open the link, then sign in.',
    },
    verify: {
      title: 'Confirm your address',
      pending: 'Confirming your address…',
      done: 'Your address is confirmed. You can sign in now.',
      missingToken: 'This link has no confirmation token. Open the link from the message again.',
      signIn: 'Go to sign in',
    },
    fields: {
      email: 'Email address',
      password: 'Password',
      newPassword: 'New password',
    },
    providers: {
      divider: 'or',
      continueWith: (label: string) => `Continue with ${label}`,
      redirecting: (label: string) => `Taking you to ${label}…`,
      callback: {
        title: 'Signing you in',
        pending: 'Finishing the sign-in…',
        back: 'Back to sign in',
      },
      failures: {
        refused: 'The sign-in was cancelled, or the provider did not confirm it. Try again.',
        'invalid-state':
          'This sign-in could not be checked, because it was started in another browser or has expired. Start it again from here.',
        'no-email':
          'The provider did not share your email address, so there is no account to sign in to. Allow access to the address, or register with a password.',
        failed: 'The sign-in with the provider did not work. Try again in a moment.',
      } satisfies Record<OAuthFailure, string>,
    },
    forgotPassword: {
      title: 'Reset your password',
      description:
        'Enter the address of your account and we will send a link to choose a new password.',
      submit: 'Send the link',
      submitting: 'Sending…',
      doneTitle: 'Check your mail',
      doneText: 'If this address has an account, a link to choose a new password is on its way.',
      back: 'Back to sign in',
    },
    resetPassword: {
      title: 'Choose a new password',
      description:
        'The password must have at least 12 characters and not contain your email address.',
      submit: 'Save the password',
      submitting: 'Saving…',
      missingToken: 'This link has no reset token. Open the link from the message again.',
      doneTitle: 'Password changed',
      doneText: 'Your password is changed. Sign in with the new one.',
      signIn: 'Go to sign in',
      askAgain: 'Ask for a new link',
    },
    signOut: 'Sign out',
    signingOut: 'Signing out…',
    settings: {
      link: 'Settings',
      title: 'Settings of your account',
      providerKeys: {
        title: 'Provider keys',
        description:
          'A step that reads with a cloud model sends the key of its provider that you save here, and the provider bills your account for what the step asks. A key is stored encrypted and never shown again.',
        loading: 'Reading the keys…',
        saved: 'Key saved',
        notSaved: 'No key',
        field: (label: string) => `Key of ${label}`,
        placeholder: 'Paste the key',
        replace: 'Paste a new key to replace the saved one',
        save: 'Save',
        saveFor: (label: string) => `Save the key for ${label}`,
        saving: 'Saving…',
        remove: 'Remove',
        removeFor: (label: string) => `Remove the key for ${label}`,
        removing: 'Removing…',
      },
    },
  },
  books: {
    title: 'Your books',
    empty: 'You have no books yet. Create one to start uploading its scans.',
    create: {
      open: 'New book',
      title: 'New book',
      description: 'Give the book a title. You can upload its scans on the next screen.',
      titleLabel: 'Title',
      subtitleLabel: 'Subtitle (optional)',
      submit: 'Create book',
      submitting: 'Creating…',
    },
    delete: {
      title: 'Delete this book?',
      description: (title: string) =>
        `“${title}” will be deleted with its uploaded files, scans and pages. This cannot be undone.`,
      submit: 'Delete book',
      submitting: 'Deleting…',
    },
    counts: {
      pages: (count: number) => `${count} ${pluralize(count, 'page', 'pages')}`,
    },
    import: {
      open: 'Import a book',
      importing: 'Importing…',
      label: 'Archive of a book',
    },
    untitled: 'Untitled book',
  },
  book: {
    orthography: {
      unknown: 'Unknown',
      'pre-reform': 'Pre-reform',
      modern: 'Modern',
    } satisfies Record<Orthography, string>,
    script: {
      unknown: 'Unknown',
      cyrillic: 'Cyrillic',
      latin: 'Latin',
      mixed: 'Mixed',
    } satisfies Record<Script, string>,
    sources: {
      scans: (count: number) => `${count} ${pluralize(count, 'scan', 'scans')}`,
      imported: (date: string) => `Imported ${date}`,
      remove: 'Delete this file…',
      removeTitle: 'Delete this file?',
      removeDescription: (name: string, scans: number) =>
        `${name} is deleted with its ${scans} ${pluralize(scans, 'scan', 'scans')}. The pages cut from it stay in the book with their images, but cannot be cut from the scan again.`,
      removeSubmit: 'Delete file',
      removing: 'Deleting…',
    },
    scans: {
      empty: 'The scans appear here as the uploaded files are imported.',
      label: (position: number) => `Scan ${position}`,
      pending: 'Preparing images…',
      size: (width: number, height: number) => `${width} × ${height} px`,
    },
  },
  about: {
    navigation: 'Sections of the description',
    sections: {
      title: 'Title and authors',
      publication: 'Publication',
      copy: 'Physical copy',
      subjects: 'Subjects and rights',
      notes: 'Notes',
      storage: 'Image storage',
    } satisfies Record<Section, string>,
    delete: 'Delete the book',
    download: 'Download the book',
    clearResults: {
      open: 'Clear old results',
      title: 'Clear old results?',
      counting: 'Counting the old results…',
      unavailable: 'The old results could not be counted.',
      nothing: 'The book has no old results to clear.',
      description: (versions: number, size: string) =>
        `${versions} old ${pluralize(versions, 'result', 'results')} of the pages will be deleted with their pictures, which frees ${size}. The current results, the results marked Good or with a comment, and the results they are made from stay. This cannot be undone.`,
      submit: 'Clear',
      submitting: 'Clearing…',
    },
    fields: {
      title: 'Title',
      subtitle: 'Subtitle',
      parallelTitles: 'Titles in other languages',
      originalTitle: 'Original title',
      contributors: 'Contributors',
      languages: 'Languages',
      orthography: 'Orthography',
      script: 'Script',
      place: 'Place',
      publisher: 'Publisher',
      printer: 'Printer',
      year: 'Year',
      edition: 'Edition',
      censorship: 'Censorship permit',
      series: 'Series',
      seriesNumber: 'Number in the series',
      volume: 'Volume',
      printedPagination: 'Printed pagination',
      height: 'Height, cm',
      illustrations: 'Illustrations',
      binding: 'Binding',
      identifiers: 'Identifiers',
      copyHolder: 'Held by',
      copyNotes: 'Notes on the copy',
      subjects: 'Subjects',
      rights: 'Rights',
      notes: 'Notes',
    },
    hints: {
      parallelTitles: 'One title per line.',
      languages: 'Three-letter ISO 639-3 codes such as rus or bel, separated by spaces.',
      subjects: 'One subject per line.',
      year: 'As printed: 1896, [1896] or 1896-1897.',
      censorship: 'The permit line with its date, as printed on the back of the title page.',
      printedPagination: 'As on a library card, for example XII, 340 p., 8 plates.',
    },
    contributors: {
      name: 'Name as printed',
      role: 'Role',
      add: 'Add a contributor',
      remove: (name: string) => `Remove ${name === '' ? 'the contributor' : name}`,
    },
    identifiers: {
      scheme: 'Kind',
      value: 'Value',
      add: 'Add an identifier',
      remove: (value: string) => `Remove ${value === '' ? 'the identifier' : value}`,
    },
    roles: {
      aut: 'Author',
      edt: 'Editor',
      com: 'Compiler',
      trl: 'Translator',
      ill: 'Illustrator',
      egr: 'Engraver',
      ltg: 'Lithographer',
      pht: 'Photographer',
      wpr: 'Writer of preface',
      win: 'Writer of introduction',
      ann: 'Annotator',
      cmm: 'Commentator',
      dte: 'Dedicatee',
      ctb: 'Contributor',
      oth: 'Other',
    } satisfies Record<ContributorRole, string>,
    schemes: {
      isbn: 'ISBN',
      oclc: 'OCLC number',
      lccn: 'LCCN',
      shelfmark: 'Shelfmark',
      url: 'Web address',
    } satisfies Record<IdentifierScheme, string>,
    rights: {
      unknown: 'Unknown',
      'public-domain': 'Public domain',
      'in-copyright': 'In copyright',
    } satisfies Record<RightsStatus, string>,
    imagePolicy: {
      legend: 'How the images are stored',
      options: {
        compact: {
          label: 'Compact',
          description: 'Gray and colour pages are stored as JPEG, which takes less space.',
        },
        lossless: {
          label: 'Lossless',
          description:
            'Gray and colour pages are stored as PNG, which loses nothing and takes more space.',
        },
      } satisfies Record<ImagePolicy, { label: string; description: string }>,
      note: 'Black-and-white pages are always stored as PNG. A change applies to the images written after it, and the images already stored stay as they are.',
    },
    suggestion: {
      found: (file: string, what: string) => `The file ${file} suggests ${what}.`,
      fields: {
        title: 'a title',
        contributors: 'contributors',
        publisher: 'a publisher',
        publication_year: 'a year',
        languages: 'languages',
        identifiers: 'identifiers',
        subjects: 'subjects',
      } satisfies Record<SuggestedField, string>,
      rows: {
        title: 'Title',
        contributors: 'Contributors',
        publisher: 'Publisher',
        publication_year: 'Year',
        languages: 'Languages',
        identifiers: 'Identifiers',
        subjects: 'Subjects',
      } satisfies Record<SuggestedField, string>,
      use: 'Use in the description',
    },
    status: {
      idle: 'Changes are saved automatically.',
      saving: 'Saving…',
      saved: (when: string) => `Saved automatically · ${when}`,
      failed: (reason: string) => `Not saved: ${reason}`,
      invalid: 'Some changes are not saved yet. Fix the marked fields.',
      retry: 'Try again',
    },
    problems: {
      'title-empty': 'The title cannot be empty.',
      'language-code': 'Use three-letter codes such as rus or bel.',
      'height-range': 'Enter a whole number of centimetres from 1 to 200.',
      'contributor-name': 'Fill in the name of every contributor.',
      'identifier-value': 'Fill in the value of every identifier.',
    } satisfies Record<Problem, string>,
  },
  library: {
    count: (count: number) => `${count} ${pluralize(count, 'book', 'books')}`,
    noFiles: 'No files yet',
    stages: (done: number, total: number) => `${done} of ${total} stages done`,
    next: 'Next stage',
    allDone: 'Everything available is done',
    legend: 'Each bar shows the ten stages of a book.',
  },
  pages: {
    kinds: {
      cover: 'Cover',
      'back-cover': 'Back cover',
      endpaper: 'Endpaper',
      frontispiece: 'Frontispiece',
      title: 'Title page',
      text: 'Text',
      plate: 'Plate',
      blank: 'Blank',
      other: 'Other',
    } satisfies Record<PageKind, string>,
    contentTypes: {
      text: 'Text',
      'color-picture': 'Colour picture',
      'bw-picture': 'Black-and-white picture',
    } satisfies Record<ContentType, string>,
    contentSources: {
      detected: 'Found by the program',
      hand: 'Set by hand',
      kind: 'Given by the kind of the page',
    } satisfies Record<ContentSource, string>,
    excluded: 'Excluded',
    position: (position: number) => `№ ${position}`,
    name: (position: number, label: string) =>
      label === '' ? `page ${position}` : `page ${label} (${position})`,
    noImage: 'No image',
    preparing: 'Preparing image…',
    conflict: (reason: string) =>
      `Nothing was changed: the pages were changed elsewhere or that place is taken. The list shows the pages as they are now.${reason === '' ? '' : ` ${reason}`}`,
    labelStyles: {
      arabic: '1, 2, 3',
      'roman-lower': 'i, ii, iii',
      'roman-upper': 'I, II, III',
      'alpha-lower': 'a, b, c',
      'alpha-upper': 'A, B, C',
      none: 'No numbers (erase the labels)',
    } satisfies Record<LabelStyle, string>,
    edit: {
      title: (name: string) => `Edit ${name}`,
      description:
        'Change the printed number, the kind and the notes of the page, or leave it out of the book.',
      label: 'Printed number',
      labelHint: 'Leave empty for a page without a number.',
      kind: 'Kind of page',
      included: 'Part of the book',
      notes: 'Notes',
      group: 'Group',
      groupHint:
        'A name of your own for pages that a stage should treat alike. Leave empty for no group.',
      save: 'Save',
      saving: 'Saving…',
      scanSection: 'Scan',
      noScan: 'This page has no scan.',
      attach: 'Bind a scan',
      remove: 'Delete page',
      removeNamed: (name: string) => `Delete page: ${name}`,
    },
    remove: {
      title: 'Delete this page?',
      description: (name: string) =>
        `The ${name} is deleted with its images and versions. Its scan and its source stay.`,
      submit: 'Delete page',
      submitting: 'Deleting…',
      back: 'Back',
    },
    attach: {
      title: 'Bind a scan',
      description: (name: string) =>
        `Choose the scan that becomes the image of ${name}, which stands for a missing page.`,
      source: 'File',
      scan: (number: number, label: string) =>
        label === '' ? `Scan ${number}` : `Scan ${number} (${label})`,
      noScans: 'This file has no scans yet.',
      noSources: 'There are no files to take a scan from. Upload files to the book first.',
      takeOver: 'Take the scan from the page that shows it now',
      takeOverHint: 'That page is deleted, so the scan is shown by this page only.',
      submit: 'Bind scan',
      submitting: 'Binding…',
      back: 'Back',
    },
  },
  stages: {
    phases: {
      prepare: 'Prepare',
      image: 'Image',
      text: 'Text',
      publish: 'Publish',
    } satisfies Record<Phase, string>,
    names: {
      import: 'Import',
      'page-split': 'Split',
      'page-order': 'Order',
      geometry: 'Geometry',
      cleanup: 'Cleanup',
      layout: 'Layout',
      background: 'Background',
      recognition: 'Recognition',
      proofreading: 'Proofreading',
      typesetting: 'Typesetting',
    } satisfies Record<Stage, string>,
    summaries: {
      import: 'Upload the files of the book. Each file holds scans, and the scans become pages.',
      'page-split': 'Cut every scan of two facing pages into a left page and a right page.',
      'page-order': 'Put the pages in the order of the book, number them and add the missing ones.',
      geometry: 'Straighten each page so its lines of text run level.',
      cleanup: 'Remove specks and stains, and make a black-and-white copy of each page.',
      layout: 'Mark the text, the headings, the pictures and the page numbers on each page.',
      background: 'Give every page of the book one even background.',
      recognition: 'Read the text of each page.',
      proofreading: 'Check the recognised text line by line and correct it.',
      typesetting: 'Set the corrected text as a new edition of the book.',
    } satisfies Record<Stage, string>,
    status: {
      done: 'Done',
      attention: 'Needs a look',
      running: 'Running',
      waiting: 'Waiting',
      unavailable: 'Soon',
    } satisfies Record<StageStatus, string>,
    pageStatus: {
      fresh: 'Up to date',
      stale: 'Out of date',
      failed: 'Failed',
      'not-run': 'Not processed',
    } satisfies Record<PageStageStatus, string>,
    review: {
      'low-confidence': 'Check: the step was not sure of its result',
      'not-applied': 'Check: the step left the page as it was',
      'unsure-gutter': 'Check: the gutter of the spread was not found for certain',
      'narrow-gutter': 'Check: narrow scan with a gutter in the middle',
      'cut-by-edge': 'Check: text may be cut by the edge of the scan',
      'size-differs': 'Check: the text of this page differs too much in size',
      'few-lines': 'Check: too few lines of text to tell how the page is bent',
      'high-residual': 'Check: the lines are still bent after dewarping',
      'loose-lines': 'Check: some lines were too short to fill their width',
      'unchecked-lines': 'Check: some lines wait for a person to read them',
      'stale-corrections': 'Check: a correction lost its line when the page was read again',
    } satisfies Record<ReviewReason, string>,
  },
  viewer: {
    title: 'Pages',
    back: 'Back to the book',
    loading: 'Loading the pages…',
    empty: 'This book has no pages yet. Upload files to the book to see them here.',
    unknownPage: 'The page in this link is not in the book any more, so the first page is shown.',
    noImage: 'This page has no image yet.',
    loadFailed: 'The image of this page could not be loaded. It may still be being prepared.',
    ready: 'Page shown',
    caption: (label: string, position: number, count: number) =>
      `${label === '' ? 'No number' : `Page ${label}`} · ${position} of ${count}`,
    toolbar: {
      first: 'First page',
      previous: 'Previous page',
      next: 'Next page',
      last: 'Last page',
      slider: 'Position in the book',
      goTo: 'Go to position',
      goToSubmit: 'Go',
      goToOf: (count: number) => `of ${count}`,
      fitPage: 'Fit the whole page',
      fitWidth: 'Fit to width',
      zoomIn: 'Zoom in',
      zoomOut: 'Zoom out',
      onePage: 'One page',
      twoPages: 'Two pages',
      showPanel: 'Show the page panel',
      hidePanel: 'Hide the page panel',
    },
    actions: {
      edit: (name: string) => `Edit ${name}`,
      move: (name: string) => `Move ${name}`,
      editShort: 'Edit',
      moveShort: 'Move',
    },
    panel: {
      title: 'Page panel',
      page: (position: number, label: string) =>
        label === '' ? `Page at position ${position}` : `Page ${label}, position ${position}`,
    },
  },
  workspace: {
    unknownStage: 'This book has no such stage.',
    header: {
      library: 'Library',
      read: 'Read the book',
      accountMenu: 'Account menu',
    },
    history: {
      title: 'History of this page',
      count: (count: number) => `${count} ${pluralize(count, 'event', 'events')}`,
      noHistory: 'This stage keeps no history of its pages.',
    },
    bar: {
      label: 'Stages of the book',
      about: 'About the book',
      otherStages: 'Other stages',
      stageOrder: 'Order of the image stages',
    },
    stageOrder: {
      title: 'Order of the image stages',
      description:
        'Geometry always comes first. Each stage below reads the pages of the stage above it, so moving a stage puts the stages whose pages change out of date. Their results are kept.',
      list: 'Image stages after Geometry',
      up: (stage: string) => `Move ${stage} up`,
      down: (stage: string) => `Move ${stage} down`,
      issues: {
        usual: 'Steps that read a stage the saved order puts later',
        required:
          'Steps that cannot work in the saved order. Put the stages in another order or change the settings of these steps',
      } satisfies Record<OrderRuleKind, string>,
      issue: (
        step: string,
        stage: string,
        other: string,
        kinds: readonly string[],
        reason: string,
      ) =>
        `${step} in ${stage} comes before ${other} in the recipes for ${kinds.join(', ')}. ${reason}`,
      done: 'Done',
      save: 'Save the order',
      working: 'Saving…',
    },
    layout: {
      toggleStrip: 'Show or hide the pages',
      togglePanel: 'Show or hide the stage panel',
      panelTitle: 'Stage panel',
    },
    strip: {
      title: 'Pages',
      countOf: (shown: number, total: number) => `${shown} of ${total}`,
      filters: {
        all: 'All',
        check: (count: number) => `Check ${count}`,
        bad: (count: number) => `Marked bad ${count}`,
        leftOut: (count: number) => `Left out ${count}`,
        wide: (count: number) => `Wide ${count}`,
      },
      stopped: {
        label: 'Stopped at step',
        all: 'Any step',
        option: (title: string, pages: number) => `Stopped at ${title} · ${pages}`,
      },
      flag: {
        label: 'Pages of the step',
        all: 'Any page',
        empty: 'No page of the book carries this reason at the open step.',
        option: (flag: StepFlag, pages: number) => `${STEP_FLAG_NAMES[flag]} · ${pages}`,
      },
      kind: {
        label: 'Kind of page',
        all: 'All kinds',
        option: (name: string, pages: number) => `${name} · ${pages}`,
      },
      grid: 'Show the pages as a grid',
      list: 'Show the pages as a strip',
      leftOut: 'Left out',
      content: {
        // The word after the mark of a picture, which a page of text goes without
        short: { text: '', 'color-picture': 'Colour', 'bw-picture': 'B/W' } satisfies Record<
          ContentType,
          string
        >,
        mark: (type: string, source: string) => `${type} · ${source}`,
      },
      markedBad: 'Result marked bad',
      empty: {
        all: 'This book has no pages yet.',
        check: 'No page needs a look in this stage.',
        bad: 'No page has a result marked bad.',
        'left-out': 'No page is left out of the book.',
        wide: 'No scan of this book is wider than tall.',
      } satisfies Record<PageFilter, string>,
    },
    grid: {
      selected: (count: number) =>
        count === 0
          ? 'No pages selected'
          : `${count} ${pluralize(count, 'page', 'pages')} selected`,
      clear: 'Clear the selection',
    },
    canvas: {
      toolbar: 'Page controls',
      compare: 'Before / after',
      grid: 'Grid',
      gridTitle: 'Show or hide the grid over the page (G)',
      compareSoon: 'Comparing a page with the stage before it comes with processing',
      empty: 'This book has no pages yet. Add files on the Import stage to see them here.',
    },
    steps: {
      label: 'Steps of the stage',
      open: (number: number, title: string) => `Open step ${number}, ${title}`,
      off: 'Off',
      reading: 'Reading the page',
      state: {
        default: 'Default shape',
        found: 'Found by the step',
        'by-hand': 'Set by hand',
        skipped: 'Skipped on this page',
      } satisfies Record<FigureState, string>,
      marks: { text: '¶', picture: '▣' } satisfies Record<ContentMark, string>,
      canvas: {
        before: (title: string) => `Input of ${title}`,
        after: (title: string) => `Result of ${title}`,
      },
      catalogue: {
        open: ADD_STEP,
        title: (stage: string) => `Add a ${stage.toLowerCase()} step`,
        hint: ADD_STEP_HINT,
        openHint: `${ADD_STEP}. ${ADD_STEP_HINT}`,
        saveFirst:
          'The steps have changes that are not saved. Save or discard them, then add a step.',
        stale: (pages: number) =>
          `Adding a step makes ${pages} ${pluralize(pages, 'page', 'pages')} out of date.`,
        refused: (reason: string) =>
          `This step cannot stand in the usual order. ${reason} Switch to the free order in the steps window to add it anyway.`,
        missing: (reason: string) =>
          `The recipe goes without a step it has to keep. ${reason} Switch that step on in the steps window, or add it if the recipe has none. The free order takes the new step as it is.`,
      },
      gear: {
        open: 'Steps of the stage',
        title: (stage: string) => `Steps of ${stage}`,
        hint: 'Drag a step to reorder, switch it off or remove it. Nothing changes until the steps are saved.',

        reset: {
          open: 'Reset to the default steps',
          hint: 'Put back the built-in steps of this stage',
          title: 'Reset to the default steps?',
          body: (pages: number) =>
            `The steps of this recipe are replaced by the default ones, and the settings and hand edits that pages kept for the old steps no longer belong to any step. ${
              pages === 0
                ? 'No page is made out of date.'
                : `${pages} ${pluralize(pages, 'page', 'pages')} will be out of date.`
            }`,
          unsaved: 'The changes of the steps that are not saved yet are dropped.',
          confirm: 'Reset the steps',
          working: 'Resetting…',
          cancel: 'Cancel',
        },
      },
    },
    stepPanel: {
      off: 'This step is off, so a run and a preview skip it.',
      notReached:
        'The page has not been through the earlier steps yet, so this step reads the page as it is.',
      carry: {
        title: 'the shape',
        hint: 'The whole shape set by hand goes to the pages you choose. A page that set its own shape keeps it.',
      },
      reset: 'Reset to defaults',
      resetHint:
        'Put every setting of this step back to those of a new step, its method included. Values for parts of the book stay. Nothing changes until the recipe is saved.',
    },
  },
  order: {
    toolbar: {
      label: 'Layout of the pages',
      pages: 'Pages',
      spreads: 'Spreads',
      number: 'Number pages',
      insert: 'Insert',
      size: 'Size',
    },
    grid: {
      empty: 'This book has no pages yet. Add files on the Import stage to see them here.',
      hintDrag: 'Drag pages to reorder',
      hintRange: 'click to select a range',
      hintAdd: 'click to add one',
      shift: 'Shift',
      ctrl: 'Ctrl',
      dismiss: 'Dismiss',
    },
    tile: {
      noNumber: 'no number',
      position: (position: number) => `#${position}`,
      printed: (label: string) => `p. ${label}`,
      leftOut: 'Left out of the book',
      missing: 'Missing page',
      renumbered: (before: string, after: string) => `The number ${before} becomes ${after}`,
      hidden: 'The number is erased',
      manual: 'Number set by hand',
      section: (name: string) => `Section: ${name}`,
    },
    gap: {
      title: (first: string, last: string, count: number) =>
        count === 1 ? `p. ${first} missing?` : `p. ${first}–${last} missing?`,
      jump: (from: string, to: string) => `The numbers jump from ${from} to ${to}`,
      add: 'Add missing',
      adding: 'Adding…',
    },
    drag: {
      stack: (count: number) => `${count} pages`,
      instructions:
        'To pick up a page, press Space. Move it with the arrow keys, drop it with Space, and cancel with Escape. A selected page takes the whole selection with it.',
      pickedUp: (name: string, count: number) =>
        count > 1 ? `Picked up ${name} with ${count - 1} more.` : `Picked up ${name}.`,
      over: (name: string) => `Over ${name}.`,
      overSelf: 'Over the pages being moved, which is no place.',
      dropped: (name: string) => `Dropped next to ${name}.`,
      cancelled: 'Move cancelled. The pages stay where they were.',
    },
    panel: {
      nothing:
        'Select pages to change their kind, number or place. A click selects a page, Shift with a click a range, and Ctrl with a click adds one.',
      selected: (count: number, range: string) =>
        `${count} ${pluralize(count, 'page', 'pages')} selected${range === '' ? '' : ` · ${range}`}`,
      range: (first: string, last: string) => (first === last ? first : `${first}–${last}`),
      more: (count: number) => `+${count}`,
      kind: 'What these pages are',
      mixedKind: 'Different kinds',
      included: 'Part of the book',
      includedHint: 'Off: kept, but left out of every later stage',
      includedMixed: 'Some of these pages are left out of the book.',
      label: 'Printed number',
      labelHint: 'Leave empty for a page without a number.',
      notes: 'Notes',
      notesMixed: 'The notes differ between these pages. Typing here replaces them all.',
      move: 'Move to another place…',
      number: 'Number from here…',
      insert: 'Insert a page before / after…',
      attach: 'Attach a scan…',
      delete: (count: number) => `Delete ${count} ${pluralize(count, 'page', 'pages')}…`,
      leaf: {
        title: 'Image of the page',
        options: {
          scan: {
            label: 'Keep the scan',
            hint: 'The page goes through Geometry and Cleanup as it is.',
          },
          white: {
            label: 'White leaf',
            hint: 'A white page of the size of the book. Geometry and Cleanup skip it.',
          },
          paper: {
            label: 'Paper of the book',
            hint: 'Filled with the paper colour of the pages around it, later with the paper of Background.',
          },
        } satisfies Record<BlankFill, { label: string; hint: string }>,
        applyAll: (count: number) =>
          `Apply to all ${count} Blank ${pluralize(count, 'page', 'pages')}`,
        applyHint: 'The scan is kept and comes back with “Keep the scan”.',
        replaced: (count: number) =>
          `${count} ${pluralize(count, 'page', 'pages')} now ${pluralize(count, 'shows', 'show')} the scan instead of the leaf.`,
      },
      places: {
        title: (count: number) => `${count} ${pluralize(count, 'place', 'places')} to check.`,
        jump: (from: string, to: string) => `The numbers jump from ${from} to ${to}.`,
        jumps: (count: number) => `The numbers jump in ${count} places.`,
        waiting: (name: string) => `${name} has no scan yet.`,
        waitingMany: (count: number) => `${count} pages have no scan yet.`,
        show: 'Show them',
        showNext: 'Show the next one',
      },
    },
    insert: {
      blankBefore: 'Blank leaf before',
      blankAfter: 'Blank leaf after',
      missingBefore: 'Missing page before',
      missingAfter: 'Missing page after',
      blankEnd: 'Blank leaf at the end',
      missingEnd: 'Missing page at the end',
    },
    numbering: {
      title: 'Number pages',
      description:
        'Makes a section of the pagination: the pages from the first to the last get the numbers, and the page after them starts a section without numbers unless one starts there already. The sections are listed under Pagination of the book, where they can be changed. You see the result on the pages before anything is saved.',
      preview:
        'Preview. New numbers are shown in blue, the old ones struck out. Nothing is saved until you apply.',
      first: 'From',
      last: 'To',
      start: 'First number',
      style: 'Style',
      styles: {
        arabic: '1, 2, 3',
        'roman-lower': 'i, ii, iii',
        'roman-upper': 'I, II, III',
        'alpha-lower': 'a, b, c',
        'alpha-upper': 'A, B, C',
        none: 'None',
      } satisfies Record<LabelStyle, string>,
      bracketed: 'In brackets',
      bracketedHint: 'For numbers not printed on the page, like [1]',
      skip: 'Pages that get no number',
      skipHint: 'They keep their place but are skipped by the count, as in a printed book.',
      page: (position: number, label: string, kind: string) =>
        [`#${position}`, label, kind].filter((part) => part !== '').join(' · '),
      backwards: 'The first page stands after the last page. Choose a range that runs forward.',
      counts: (numbered: number, skipped: number) =>
        `${numbered} ${pluralize(numbered, 'page gets', 'pages get')} a new number · ${skipped} ${pluralize(skipped, 'is', 'are')} skipped`,
      loading: 'Working out the numbers…',
      hides: {
        title: 'This hides a gap.',
        text: (from: string, to: string) =>
          `The printed numbers jump from ${from} to ${to}. Numbering straight through makes the jump disappear, and the missing pages with it.`,
        textMany: (count: number) =>
          `The printed numbers jump in ${count} places. Numbering straight through makes the jumps disappear, and the missing pages with them.`,
        addFirst: 'Add the missing pages first',
        twoRuns: 'Number in two runs',
      },
      apply: 'Apply numbers',
      applying: 'Applying…',
    },
    sections: {
      title: 'Pagination of the book',
      add: 'Section',
      addLabel: 'Add a section',
      list: 'Sections of the pagination',
      empty: 'No section numbers the pages yet. Add one to start from the selected page.',
      hint: 'Moving or inserting a page renumbers its section. A number typed by hand stays as it is.',
      unnamed: (ordinal: number) => `Section ${ordinal}`,
      range: (first: number, last: number) => (first === last ? `#${first}` : `#${first}–#${last}`),
      numbers: (first: string, last: string) => (first === last ? first : `${first}–${last}`),
      noNumbers: '—',
      ownSequence: 'Own sequence',
      styleNames: {
        arabic: 'Arabic',
        'roman-lower': 'Roman, lower case',
        'roman-upper': 'Roman, upper case',
        'alpha-lower': 'Letters, lower case',
        'alpha-upper': 'Letters, upper case',
        none: 'No numbers',
      } satisfies Record<LabelStyle, string>,
      from: (name: string, start: number) => (start === 1 ? name : `${name} from ${start}`),
      displays: {
        printed: {
          label: 'Printed',
          hint: 'The number stands on the page.',
        },
        counted: {
          label: 'Counted, not printed',
          hint: 'The page is counted and its number is shown in brackets, like [iii], but not printed on the page.',
        },
        'not-counted': {
          label: 'Not counted',
          hint: 'The page has no number and is left out of the count, like a cover or an endpaper.',
        },
      } satisfies Record<NumberDisplay, { label: string; hint: string }>,
      form: {
        addTitle: 'New section',
        editTitle: 'Edit the section',
        description:
          'A section numbers the pages from the page it starts at until the next section starts.',
        name: 'Name',
        namePlaceholder: 'Preface',
        first: 'Starts at',
        style: 'Style',
        start: 'First number',
        prefix: 'Prefix',
        prefixHint: 'Written before every number, like Plate for Plate I.',
        display: 'How the pages show their numbers',
        kinds: 'Own sequence for these kinds of page',
        kindsHint:
          'Leave empty to number the pages of the book in turn. With kinds chosen, only pages of those kinds take part, and they are counted apart from the other pages.',
        save: 'Save the section',
        saving: 'Saving…',
        remove: 'Delete the section',
        removing: 'Deleting…',
      },
    },
    move: {
      title: (count: number) => `Move ${count} ${pluralize(count, 'page', 'pages')}`,
      sourceTitle: (name: string) => `Move the pages of ${name}`,
      description: (count: number) =>
        count === 1
          ? 'Pick the page to put it next to.'
          : `The ${count} pages stay together and keep their order. Pick the page to put them next to.`,
      before: 'Before',
      after: 'After',
      side: 'Side of the page',
      search: 'Page number or position',
      searchLabel: 'Find a page',
      noMatch: 'No page has that number or position.',
      strip: 'Pages to put them next to',
      stripPage: (name: string) => `Put them next to ${name}`,
      moving: 'Moves with the others',
      reading: 'The book will read',
      more: '…',
      noAnchor: 'There is no other page to put them next to.',
      submit: (side: 'before' | 'after', name: string) => `Move ${side} ${name}`,
      submitting: 'Moving…',
    },
    remove: {
      title: (count: number) => `Delete ${count} ${pluralize(count, 'page', 'pages')}?`,
      description:
        'The pages are deleted with their images and versions. Their scans and files stay.',
      submit: (count: number) => `Delete ${count} ${pluralize(count, 'page', 'pages')}`,
      submitting: 'Deleting…',
    },
  },
  activity: {
    title: 'Activity',
    thisBook: 'This book',
    idle: 'Activity',
    empty: 'Nothing has run in this book yet.',
    stop: 'Stop',
    kinds: {
      'import-source': 'Import',
      'prepare-pages': 'Preparing pages',
      'run-stage': 'Stage run',
      'preview-step': 'Preview',
      'cut-tiles': 'Cutting tiles',
      'collect-versions': 'Clearing old results',
      'measure-book': 'Measuring the book',
      'detect-content': 'Detecting what pages show',
      'clear-step': 'Clearing a step on a page',
      'choose-version': 'Choosing a result',
      'install-model': 'Installing a model',
      'bind-edition': 'Binding the book',
    } satisfies Record<JobKind, string>,
    stageRun: (stage: string) => `${stage} run`,
    chip: (kind: string, progress: { done: number; total: number }) =>
      progress.total > 0 ? `${kind} · ${progress.done} of ${progress.total}` : `${kind}…`,
    detail: (state: JobState, time: string, progress: { done: number; total: number }) => {
      const at = time === '' ? '' : ` ${time}`;
      switch (state) {
        case 'queued':
          return 'Waiting to start';
        case 'running':
          return progress.total > 0
            ? `Started${at} · ${progress.done} of ${progress.total} done`
            : `Started${at}`;
        case 'succeeded':
          return `Finished${at}`;
        case 'failed':
          return `Failed${at}`;
        case 'cancelled':
          return `Stopped${at}`;
      }
    },
  },
  shortcuts: {
    open: 'Keyboard shortcuts',
    title: 'Keyboard shortcuts',
    hint: 'Press ? anywhere in a book to see this.',
    groups: [
      {
        title: 'Pages',
        items: [
          { label: 'Previous or next page', keys: ['←', '→'] },
          { label: 'First or last page', keys: ['Home', 'End'] },
        ],
      },
      {
        title: 'Stages',
        items: [
          { label: 'Go to stage 1 to 9', keys: ['Alt', '1…9'] },
          { label: 'Go to Typesetting', keys: ['Alt', '0'] },
          { label: 'About the book', keys: ['Alt', 'I'] },
        ],
      },
      {
        title: 'Page editors',
        items: [
          { label: 'Move the split line by 1 px or by 10 px', keys: ['←', '→', 'Shift'] },
          { label: 'Turn the page by 0.1°', keys: ['Alt', 'Wheel'] },
          { label: 'Turn the page by 0.05° on the Deskew step', keys: ['←', '→'] },
          { label: 'Take back the last change', keys: ['Ctrl', 'Z'] },
        ],
      },
      {
        title: 'Screen',
        items: [
          { label: 'Show or hide the grid of a Geometry step', keys: ['G'] },
          { label: 'Show these shortcuts', keys: ['?'] },
        ],
      },
    ],
  },
  upload: {
    open: 'Add files',
    title: 'Upload files',
    description:
      'Choose a folder of page images, or PDF and DjVu files. The files are imported in the order shown below.',
    dropHere: 'Drop a folder or files here',
    or: 'or',
    chooseFolder: 'Choose a folder',
    chooseFiles: 'Choose files',
    reading: 'Reading the dropped files…',
    review: {
      title: (count: number, size: string) =>
        `${count} ${pluralize(count, 'file', 'files')} to upload, ${size}`,
      sortByName: 'Sort by name',
      clear: 'Clear the list',
      remove: (name: string) => `Remove ${name}`,
      moveUp: (name: string) => `Move ${name} up`,
      moveDown: (name: string) => `Move ${name} down`,
      moveFolderUp: (name: string) => `Move the folder ${name} up`,
      moveFolderDown: (name: string) => `Move the folder ${name} down`,
      rootFolder: 'Files chosen one by one',
      empty: 'No files chosen yet.',
      nothingToUpload: 'None of the chosen files can be uploaded.',
    },
    kinds: {
      pdf: 'PDF',
      djvu: 'DjVu',
      tiff: 'TIFF',
      jpeg: 'JPEG',
      'jpeg-2000': 'JPEG 2000',
      png: 'PNG',
    } satisfies Record<FileType, string>,
    skipped: {
      title: (count: number) => `${count} ${pluralize(count, 'file', 'files')} skipped`,
      description: 'These files are not sent.',
      reasons: {
        'system-file': 'System file of the operating system, not a part of the book.',
        'unsupported-type': 'This type of file cannot be imported.',
        duplicate: 'Already in the list.',
      },
    },
    submit: (count: number) => `Upload ${count} ${pluralize(count, 'file', 'files')}`,
    submitting: 'Uploading…',
    sending: (count: number, size: string) =>
      `Sending ${count} ${pluralize(count, 'file', 'files')}, ${size}…`,
  },
  importJob: {
    title: 'Import',
    states: {
      queued: 'Waiting for a worker',
      running: 'Importing',
      succeeded: 'Finished',
      failed: 'Failed',
      cancelled: 'Cancelled',
    } satisfies Record<JobState, string>,
    dismiss: 'Dismiss',
    rejectedTitle: (count: number) => `${count} ${pluralize(count, 'file', 'files')} not imported`,
    skippedTitle: (count: number) =>
      `${count} ${pluralize(count, 'file', 'files')} not reached before the import was cancelled`,
    failedTitle: 'The import failed',
    reasons: {
      duplicate: 'Already in the book',
      unreadable: 'Cannot be read',
      'unsupported-type': 'Type not accepted',
      'system-file': 'System file',
    } satisfies Record<RejectionReason, string>,
  },
  import: {
    empty: {
      hint: 'PDF, DjVu, TIFF, JPEG or PNG files, or a whole folder of images',
      path: 'The road of the files to the pages',
      steps: {
        files: { name: 'Files', text: 'What you uploaded: a PDF, a DjVu or a folder of images' },
        scans: { name: 'Scans', text: 'Every image inside the files, as the scanner made it' },
        pages: { name: 'Pages', text: 'The pages of the book, which every later stage works on' },
      },
      tipsTitle: 'Good to know',
      tips: [
        'Scans at 300–600 dpi give the best recognition later on.',
        'A scan of an open book with two pages is fine: the next stage, Split, cuts it in two.',
        'Files of the same book in several parts can be added together. Their pages are put in the order of the files, and Order fixes the rest.',
        'The original files are kept untouched. Every stage can be run again later.',
      ],
    },
    files: {
      title: 'Files of this book',
      summary: (files: number, scans: number, size: string) =>
        `${files} ${pluralize(files, 'file', 'files')} · ${scans} ${pluralize(scans, 'scan', 'scans')} · ${size}`,
      kinds: {
        pdf: 'PDF document',
        djvu: 'DjVu document',
        tiff: 'TIFF image',
        jpeg: 'JPEG image',
        'jpeg-2000': 'JPEG 2000 image',
        png: 'PNG image',
      } satisfies Record<FileType, string>,
      done: 'Imported',
      importing: 'Importing files',
      waiting: 'Waiting to start',
      progress: (done: number, total: number) =>
        total > 0 ? `Importing ${done} of ${total}` : 'Starting…',
      stop: 'Stop',
      stopping: 'Stopping…',
    },
    scans: {
      title: (file: string) => `Scans of ${file}`,
      hint: 'Click a scan to see it large',
    },
    viewer: {
      back: 'Back to the files',
      toolbar: 'Scan controls',
      caption: (position: number, total: number) => `Scan ${position} of ${total}`,
      chip: (position: number, file: string) => `Scan ${position} · ${file}`,
    },
    panel: {
      becamePages: (scans: number, pages: number, places: string) =>
        `A file you uploaded. Its ${scans} ${pluralize(scans, 'scan', 'scans')} became ${pluralize(pages, 'page', 'pages')} ${places} of the book.`,
      noPages: 'A file you uploaded. No page of the book comes from it.',
      file: 'File',
      type: 'Type',
      size: 'Size',
      scans: 'Scans',
      resolution: 'Resolution',
      resolutionValue: (lowest: number, highest: number) =>
        lowest === highest ? `${lowest} dpi` : `${lowest}–${highest} dpi`,
      imported: 'Imported',
      found: 'Found inside the file',
      pages: 'Its pages',
      showInOrder: 'Show its pages in Order',
      moveElsewhere: 'Put its pages somewhere else…',
      deleteNote:
        'Its pages stay in the book with their images, but can no longer be cut from the file again.',
    },
  },
  profiles: {
    link: {
      label: 'Profile',
      none: 'No profile',
      noneHint: 'The steps of this recipe are not kept in a profile',
      changed: 'changed',
      changedHint: 'The steps of this book differ from the profile',
      menuTitle: (stage: string) => `Profile of ${stage}`,
      unchanged: 'The steps are those of the profile.',
      notLinked:
        'These steps are not kept in a profile. Save them as a new profile, and later changes are compared with it.',
      loadFailed: 'The profile could not be read.',
      others: 'Other profiles',
      othersEmpty: 'This book has no other profile for this stage.',
      switchHint: 'Apply this profile to the recipe shown, which replaces its steps',
      switchBlocked: 'Save the recipe or revert it before applying a profile.',
      manage: 'Manage profiles…',
      manageHint:
        'Open the library of the profiles of this book, to apply, copy, import and export them',
      save: 'Save',
      saveHint: 'Replace the steps of the profile with the steps of this book',
      saveAsNew: 'Save as new…',
      saveAsNewHint:
        'Keep the steps of this book as a new profile, which the book is then compared with',
      revert: 'Revert to profile',
      revertHint:
        'Put the steps of the profile on the screen. The recipe of the book changes when it is saved',
      saving: 'Saving…',
      saved: (name: string) => `Saved the changes to the profile “${name}”.`,
      changes: {
        label: 'Differences from the profile',
        added: (step: string) => `${step} added`,
        removed: (step: string) => `${step} removed`,
        order: 'The order of the steps changed',
        switchedOn: (step: string) => `${step} switched on`,
        switchedOff: (step: string) => `${step} switched off`,
        params: (step: string, fields: readonly string[]) =>
          `${step}: ${fields.join(', ')} changed`,
      },
    },
    save: {
      open: 'Save as profile',
      hint: 'Keep these steps as a profile of this book, to apply them to its other recipes',
      title: 'Save as a profile',
      description:
        'The steps of this recipe are kept as a profile of this book, in their order and with their settings and switches, and the recipe is compared with the new profile from now on. To use it in another book, open the profiles of that book and choose “From another book”.',
      nameLabel: 'Name of the profile',
      submit: 'Save the profile',
      submitting: 'Saving…',
      saved: (name: string) => `Saved the profile “${name}”.`,
    },
    apply: {
      leftOut: (processors: readonly string[]) =>
        `Left out, since no such processor is installed on this machine: ${processors.join(', ')}.`,
    },
    library: {
      title: 'Profiles',
      description:
        'The recipe profiles of this book, by stage. Apply one to the recipe of a kind of page, copy it, or exchange it as a file.',
      stages: 'Stages',
      allStages: 'All stages',
      empty: (stage: string) =>
        `This book has no ${stage} profile yet. Copy one with “From another book”, save the steps of this book with “From this book”, or import a profile file.`,
      emptyAll:
        'This book has no profiles yet. Copy one from another book, save the steps of this book, or import a profile file.',
      loadFailed: 'The profiles could not be read.',
      steps: {
        label: 'Steps',
        titleOff: (title: string) => `${title} (off)`,
        none: 'No steps',
      },
      applyBook: (kind: string) => `Apply to the recipe for ${kind.toLowerCase()}`,
      applyBookHint:
        'Put the steps of the profile into the recipe of the kind chosen above the list. The pages that recipe made go out of date',
      applyKind: 'Kind of page whose recipe takes the profile',
      applyDirty: 'Save the recipe or revert it first',
      applying: 'Applying…',
      appliedBook: (kind: string, name: string) =>
        `Applied the profile “${name}” to the recipe for ${kind.toLowerCase()} of this book.`,
      duplicate: 'Duplicate',
      duplicateHint: 'Keep a copy of this profile under another name',
      duplicated: (name: string) => `Saved the copy “${name}”.`,
      export: 'Export',
      exportHint: 'Save this profile as a file, to import it into another book or keep it',
      exported: (name: string) => `Saved the profile “${name}” to a file.`,
      more: (name: string) => `More about the profile ${name}`,
      copy: {
        open: 'From another book',
        source: 'Source book',
        choose: 'Choose a book',
        loading: 'Loading your books…',
        empty: 'There are no other books in your library.',
        nextPage: 'Choose another page to find a different book.',
        from: (title: string) => `Profiles from “${title}”`,
        emptySource: 'The chosen book has no saved profiles. Choose another book.',
        hint: 'Copy a profile into the open book. Later changes in either book stay separate.',
        back: 'Back to profiles',
        action: 'Copy to this book',
        copying: 'Copying…',
        done: (name: string) =>
          `Copied “${name}”. Choose a page type and apply the copy when ready.`,
      },
      fromBook: 'From this book',
      fromBookHint: 'Keep the steps of this book as a new profile',
      import: 'Import a profile file',
      importHint: 'Add the profile a file holds to this book',
      importing: 'Importing…',
      imported: (name: string) => `Imported the profile “${name}”.`,
      fileLabel: 'Profile file',
      fileProblems: {
        'not-json': 'The file is not a profile file: it does not hold JSON.',
        'not-profile':
          'The file is not a profile file: it lacks the version, stage, name or steps.',
        version:
          'The file is of a version of the profile format this application does not know, so it was not read.',
      } satisfies Record<FileProblem, string>,
    },
    page: {
      loading: 'Loading the profiles…',
      rename: 'Rename',
      renameTitle: 'Rename the profile',
      renameLabel: 'New name',
      renameSubmit: 'Rename',
      renaming: 'Renaming…',
      remove: 'Delete',
      removeTitle: 'Delete the profile',
      removeDescription: (name: string) =>
        `The profile “${name}” will be deleted from this book. The recipes that were made from it stay as they are.`,
      removeSubmit: 'Delete the profile',
      removing: 'Deleting…',
    },
  },
  processing: {
    editions: {
      title: 'Edition',
      hint: 'Bind every page kept in the book, as it is set now, into one file with the page numbers of the book. A page not set yet is left empty.',
      formats: { pdf: 'PDF', epub: 'EPUB', djvu: 'DjVu' } satisfies Record<EditionFormat, string>,
      bind: (format: string) => `Bind ${format}`,
      bindAgain: (format: string) => `Bind ${format} again`,
      binding: 'Binding…',
      download: (format: string) => `Download ${format}`,
      details: (pages: number, set: number, size: string, time: string) => {
        const count = `${pages} ${pages === 1 ? 'page' : 'pages'}`;
        return `${set === pages ? count : `${set} of ${count} set`} · ${size} · ${time}`;
      },
      outdated:
        'The pages, the description or the page numbers of the book changed since it was bound.',
    },
    loading: 'Loading the steps of this stage…',
    loadFailed: 'The steps of this stage could not be read.',
    content: {
      title: 'What the page shows',
      found: 'found',
      applyTo: 'Apply to',
      thisPage: 'This page',
      selectedPages: 'Selected pages',
      detect: 'Detect again',
      detectHint: 'Let the program decide again, also for the pages set by hand',
      detecting: 'Detecting…',
    },
    recipe: {
      label: 'Recipe',
      choose: 'Recipe of the stage',
      option: (kind: string, pages: number) =>
        `${kind} · ${pages} ${pluralize(pages, 'page', 'pages')}`,
      kinds: {
        text: 'Text',
        'color-picture': 'Colour picture',
        'bw-picture': 'Black-and-white picture',
        blank: 'Blank page',
      } satisfies Record<RecipeKind, string>,
    },
    steps: {
      title: 'Steps',
      switchLabel: (title: string) => `Run the ${title} step`,
      remove: (title: string) => `Remove the ${title} step`,
      move: (title: string) => `Move the ${title} step`,
      type: {
        open: (title: string) => `Change the type of the ${title} step`,
        title: 'Change type',
        hint: 'The step keeps its place. The settings and hand edits of the earlier type are kept and come back with it.',
        current: 'Current',
        saveFirst:
          'The steps have changes that are not saved. Save or discard them, then change a type.',
        failed: 'The type could not be changed.',
      },
      showSettings: (title: string) => `Show the settings of the ${title} step`,
      hideSettings: (title: string) => `Hide the settings of the ${title} step`,
      noSettings: 'This step has no settings.',
      list: {
        add: 'Add',
        remove: 'Remove',
        moveUp: 'Move up',
        moveDown: 'Move down',
      },
      switchedOff: 'Off: the step is kept, but a run and a preview skip it.',
      passed: (passed: number, total: number) => `${passed} of ${total} pages passed`,
      passedHint: 'Pages whose result of this stage was made through this step or a later one',
      empty: 'This recipe has no steps. Add one with the plus button.',
      unknownProcessor: 'This step is not installed on this machine.',
      outOfLimits: 'A value is outside its limits, so the recipe cannot be saved.',
      models: {
        title: 'Model',
        hint: 'The model this step reads with, which its settings choose. A model is installed once for every book.',
        loading: 'Reading the models…',
        chosen: 'Chosen',
        states: {
          ready: 'Ready',
          missing: 'Not installed',
          'needs-key': 'Needs the key of its provider',
          'no-server': 'The local model server does not answer: install Ollama and start it',
        } satisfies Record<ModelState, string>,
        addKey: 'Add the key of a provider under Provider keys in the settings of your account.',
        openSettings: 'Open the settings',
        saveBeforeSettings:
          'Save the recipe first, since leaving the stage drops its unsaved changes.',
        install: (title: string) => `Install ${title}`,
        installHint: 'Download the chosen model to this machine.',
        installing: (percent: number) => `Installing… ${percent}%`,
        waiting: 'Waiting for the jobs of this book that were started before it.',
        saveFirst: 'Save the recipe before installing the model.',
        failed: (reason: string) => `The model was not installed. ${reason}`,
      },
      measure: {
        button: 'Measure the book',
        hint: 'Read what this step recorded on every page and fill in the settings it leaves to the book. The pages of this recipe go out of date.',
        working: 'Measuring…',
        saveFirst: 'Save the recipe before measuring the book.',
        manualMargins:
          'The margins are set by hand, so measuring the book leaves them as they are and sizes the page to hold the median block with them.',
        useMeasured: 'Use measured margins',
        useMeasuredHint:
          'Let the next measure of the book fill in the margins again. Save the recipe, then measure the book.',
      },
      carry: {
        label: 'Carry over',
        ofField: (title: string) => `Carry ${title} over to other pages`,
        following: 'To the following pages',
        selected: (count: number) => `To the selected pages · ${count}`,
        kind: 'To all pages of the same kind',
        overwrite: 'Also write over pages that have a value of their own',
        done: (changed: number, skipped: number) =>
          `Carried over to ${changed} ${pluralize(changed, 'page', 'pages')}` +
          (skipped === 0
            ? '.'
            : `, ${skipped} ${pluralize(skipped, 'page was', 'pages were')} skipped for a value of their own.`),
        undo: 'Undo the carry-over',
      },
      values: {
        add: 'Value for…',
        addFor: (title: string) => `Add a value of ${title} for part of the pages`,
        menu: (title: string) => `Value of ${title} for`,
        thisPage: (name: string) => `This page · ${name}`,
        pageName: (label: string) => `p. ${label}`,
        pageAt: (place: number) => `page ${place}`,
        groupOf: (label: string) => `Group · ${label}`,
        group: 'Group',
        noGroups: 'No groups in the book',
        scopes: {
          pages: 'Pages',
          selected: 'Selected pages',
          odd: 'Odd pages',
          even: 'Even pages',
          group: 'Group',
        } satisfies Record<ValueScope | 'selected', string>,
        edit: (title: string) => `Change the value for ${title}`,
        remove: (title: string) => `Remove the value for ${title}`,
        failed: 'The value could not be saved.',
      },
      drag: {
        instructions:
          'To pick up a step, press Space. Move it with the arrow keys, drop it with Space, and cancel with Escape.',
        pickedUp: (name: string) => `Picked up the ${name} step.`,
        over: (name: string) => `Over the ${name} step.`,
        dropped: (name: string) => `Dropped the ${name} step.`,
        cancelled: 'Move cancelled. The steps stay in their order.',
        refused: (reason: string) => `This place is not allowed. ${reason}`,
        allowedInFree: (reason: string) => `Allowed in the free order. ${reason}`,
      },
      order: {
        marks: {
          usual: 'Out of place',
          required: 'Cannot work here',
        } satisfies Record<OrderRuleKind, string>,
        restore: 'Restore the usual order',
        restoreHint:
          'Put the steps in their usual order. The settings of every step stay as they are.',
        modeLabel: 'Free order',
        modeHint:
          'Let a step stand where it cannot work, or leave out a step every recipe keeps. The recipe is saved with a warning instead of being refused.',
        blocked:
          'A step stands where it cannot work, so the recipe cannot be saved. Restore the usual order, or switch to the free order.',
        missing: (reason: string) =>
          `The recipe cannot be saved without this step. ${reason} Add it back or switch it on, or switch to the free order.`,
        missingInDraft: (reason: string) =>
          `The recipe cannot be saved without this step. ${reason} Switch it on, discard the changes that removed it, or switch to the free order.`,
        missingFree: (reason: string) =>
          `The recipe goes without this step, which the free order allows. ${reason}`,
      },
    },
    soon: {
      label: 'Soon',
      steps: {
        'geometry.perspective': 'Perspective crop',
        'geometry.dewarp': 'Dewarp by mesh',
        'geometry.crop': 'Crop to the content',
      } satisfies Record<RoadmapKey, string>,
    },
    save: {
      save: 'Save',
      saveHint: 'Save the recipe',
      saving: 'Saving…',
      discard: 'Discard',
      discardHint: 'Discard the changes and go back to the saved recipe',
      unsaved: 'Changes not saved yet.',
      staleWarning: (pages: number) =>
        `Saving makes ${pages} ${pluralize(pages, 'page', 'pages')} out of date.`,
      failed: 'The recipe could not be saved.',
      saveFirst: 'Save the recipe to run it.',
    },
    footer: {
      allClear: 'Every page is up to date.',
      outOfDate: (pages: number) => `${pages} ${pluralize(pages, 'page', 'pages')} out of date`,
      failed: (pages: number) => `${pages} failed`,
      busy: (job: string) =>
        `${job} is still going. Activity at the top shows its progress and stops it.`,
      starting: 'A run is starting.',
    },
    modes: {
      label: (own: number | null) =>
        own === null
          ? 'Pages with work of their own'
          : `Pages with work of their own · ${own} among them`,
      hint: 'A run keeps the settings and the hand edits of each page. A run that drops them does so after a warning, and one undo gives them back.',
      options: {
        keep: 'Run them and keep their settings and hand edits',
        'skip-own-work': 'Leave them out',
        'drop-own-work': 'Run them by the recipe and drop their work',
      } satisfies Record<'keep' | 'skip-own-work' | 'drop-own-work', string>,
      left: (pages: number) => `−${pages}`,
      warning: {
        title: 'Drop the work of the pages?',
        body: (pages: number) =>
          `${pages} ${pluralize(pages, 'page loses', 'pages lose')} the settings and the hand edits on the steps of this run, and the run goes by the recipe.`,
        undo: 'The change is written to the history of each page, and one undo gives it back.',
        confirm: 'Run anyway',
        cancel: 'Cancel',
      },
    },
    runMenu: {
      pages: 'Pages',
      page: (label: string) => (label === '' ? 'This page' : `This page · ${label}`),
      fromPage: 'This page and the pages after it',
      selected: 'Selected pages',
      groupOf: (kind: string) => `Pages of a kind · ${kind}`,
      attention: 'Out of date and failed',
      all: 'All pages',
      throughLabel: 'Through',
      throughOpen: (step: string) => `Up to the open step · ${step}`,
      throughAll: (step: string) => `The whole stage · ${step}`,
      onPage: 'this page',
      onFromPage: (pages: number) =>
        `${pages} ${pluralize(pages, 'page', 'pages')} from this page on`,
      onSelected: (pages: number) => `${pages} selected ${pluralize(pages, 'page', 'pages')}`,
      onGroup: (pages: number, kind: string) =>
        `${pages} ${pluralize(pages, 'page', 'pages')} of the kind ${kind}`,
      onAttention: (pages: number, stale: number, failed: number) => {
        const what =
          failed === 0 ? 'out-of-date' : stale === 0 ? 'failed' : 'out-of-date and failed';
        return `${pages} ${what} ${pluralize(pages, 'page', 'pages')}`;
      },
      onAll: (pages: number) => `all ${pages} ${pluralize(pages, 'page', 'pages')}`,
      button: (again: boolean, pages: string, step: string) =>
        `${again ? 'Run again on' : 'Run on'} ${pages} through ${step}`,
      menu: 'What to run',
    },
    compare: {
      before: (stage: string) => (stage === '' ? 'Before' : `Before · result of ${stage}`),
      after: (stage: string) => `After · ${stage}`,
      swipe: 'Swipe',
      side: 'Side by side',
      off: 'After only',
      toggle: 'Before / after',
      modeLabel: 'How to compare',
      hold: 'Hold Space to see the page before',
      handle: 'Drag to compare before and after',
      none: 'Nothing comes before this stage, so there is nothing to compare.',
      spreadOnly: 'Comparing works on one page at a time.',
    },
    thisPage: {
      title: (label: string) => (label === '' ? 'This page' : `This page · ${label}`),
      notProcessed: 'This stage has not run on this page yet.',
      failed: (error: string) =>
        error === '' ? 'The step failed on this page.' : `The step failed: ${error}`,
      outOfDate: (cause: string | null) =>
        cause === null ? 'This result is out of date.' : `This result is out of date (${cause}).`,
      angle: 'Turned by',
      confidence: 'Confidence',
      binarized: 'Black and white by',
      methods: {
        otsu: 'Otsu',
        sauvola: 'Sauvola',
        wolf: 'Wolf',
        isauvola: 'ISauvola',
        su: 'Su',
        gatos: 'Gatos',
        nick: 'NICK',
        bradley: 'Bradley',
        neural: 'SBB neural network',
      } as Record<string, string>,
      threshold: 'Threshold',
      thresholdValue: (value: number) => value.toFixed(0),
      specks: 'Specks removed',
      pictures: 'Picture zones',
      blocks: 'Layout blocks',
      method: 'Found',
      cut: 'Cut at',
      slant: 'Slant of the cut',
      pages: 'Split into',
      pagesValue: (count: number) => (count === 1 ? 'One page' : 'Two pages'),
      overlap: 'Overlap',
      bend: 'Bend of the lines',
      bendValue: (perThousand: number) => `${perThousand.toFixed(1)} px per 1000 px of width`,
      lines: 'Lines followed',
      degrees: (value: number) => `${value.toFixed(1)}°`,
      pixels: (value: number) => `${Math.round(value)} px`,
      sure: (value: number) => `${value.toFixed(2)} · sure`,
      unsure: (value: number) => `${value.toFixed(2)} · unsure`,
      left: 'Left as it was',
      reviewTitle: {
        'not-applied': 'Left as it was: the step was unsure.',
        'low-confidence': 'The step was not sure of this result.',
        'unsure-gutter':
          'The gutter of this spread was not found for certain, so the cut may be off.',
        'narrow-gutter':
          'This scan is narrower than a spread, yet a gutter runs through its middle. It was kept as one page.',
        'cut-by-edge':
          'The frame of the text comes to a side where the scanner cut the paper, so the margin on that side is not known and the text may be cut.',
        'size-differs':
          'The text of this page differs too much in size from the text of the book, so it was left at its own size.',
        'few-lines':
          'Too few lines of text were found to tell how this page is bent, so it was left as it was.',
        'high-residual':
          'The lines of this page are still bent after dewarping, so the result may be off.',
        'loose-lines':
          'Some lines were too short to fill the width they were printed in, so they were set to the left instead of justified.',
        'unchecked-lines':
          'Some lines hold a word the reading doubts or a text a model suggests, and no person has checked them yet.',
        'stale-corrections':
          'The page was read again, and a line you corrected now reads otherwise, so your correction was left out.',
      },
      reviewHint: 'Set it by hand in the page editor, or change the settings and preview again.',
      stoppedAt: (title: string) =>
        `Run only through ${title}. The next stage reads this page after the rest is run.`,
      how: 'Method',
      automatic: 'Automatic',
      manual: 'By hand',
    },
    timeline: {
      hint: {
        step: 'The changes of this step on this page and the results it made, newest first. "Undo to here" takes back that change and every change after it, and Ctrl+Z takes back the newest one. A change of a batch is taken back with the rest of its batch.',
        stage:
          'The results this stage made on this page, newest first. Open a step to see its changes too.',
      },
      noPage: 'No page is chosen.',
      notSaved: 'The recipe is not saved yet, so this step has no history.',
      nothingYet: 'Nothing has happened on this page yet.',
      chips: {
        change: 'Change',
        result: 'Result',
      },
      filters: {
        group: 'Show',
        labels: {
          all: 'All',
          changes: 'Changes',
          results: 'Results',
          good: 'Good',
          bad: 'Bad',
        } satisfies Record<TimelineFilter, string>,
      },
      empty: {
        all: 'Run the stage to make a result.',
        changes: 'This step has no change on this page.',
        results: 'Run the stage to make a result.',
        good: 'No result of this page is marked good.',
        bad: 'No result of this page is marked bad.',
      } satisfies Record<TimelineFilter, string>,
      changesNeedStep: 'Open a step to see its changes',
      showMore: (count: number) => `Show ${count} more`,
      undoHere: 'Undo to here',
      undoHereLabel: (what: string) => `Undo to the change: ${what}`,
      undone: 'Undone',
      batch: 'Part of a batch',
      cancel: 'Cancel',
      confirmUndo: {
        title: (count: number) => `Undo ${count} changes?`,
        body: (count: number) =>
          `This takes back the chosen change and the ${count - 1} ${pluralize(count - 1, 'change', 'changes')} after it on this page. A change of a batch is taken back on every page of its batch.`,
        confirm: 'Undo',
      },
      confirmClear: {
        open: 'Clear the history',
        title: 'Clear the history of this page?',
        body: 'This deletes for good every change, the settings and the hand edit of this step on this page, the results of this step on this page, and the results of the later steps of the stage on this page. The step on this page is then as if it had never run or changed here. It cannot be undone.',
        confirm: 'Clear and reset',
      },
      layers: {
        settings: 'Settings of the page',
        found: 'Found by the automatic run',
        hand: 'Set by hand',
        type: 'Type of the step',
      },
      sources: {
        user: 'You',
        run: 'A run',
        'carry-over': 'A carry-over',
        undo: 'An undo',
      },
      what: (layer: string, source: string) => `${layer} · ${source}`,
      change: (before: string, after: string) => `${before} → ${after}`,
      nothing: 'nothing',
      hand: {
        frame: (left: number, top: number, width: number, height: number) =>
          `Frame: left ${left}, top ${top}, ${width} × ${height} px`,
        line: (startX: number, startY: number, endX: number, endY: number) =>
          `Line from (${startX}, ${startY}) to (${endX}, ${endY}) px`,
        angle: (degrees: string) => `Angle ${degrees}`,
        quad: 'Four corners set by hand',
        mesh: 'Mesh set by hand',
        mask: 'Mask painted by hand',
        regions: (zones: number, strokes = 0) =>
          [
            `${zones} ${pluralize(zones, 'region', 'regions')}`,
            ...(strokes > 0 ? [`${strokes} paper ${pluralize(strokes, 'stroke', 'strokes')}`] : []),
          ].join(', '),
        proof: (corrections: number) =>
          `${corrections} ${pluralize(corrections, 'line', 'lines')} corrected or confirmed by hand`,
        unknown: 'Set by hand',
      },
      failed: 'The history of this page could not be read.',
    },
    history: {
      current: 'Current',
      use: 'Use this',
      using: 'Using…',
      mark: {
        group: 'Mark of this result',
        good: 'Good',
        bad: 'Bad',
      },
      comment: {
        label: 'Comment',
        add: 'Add a comment',
        edit: 'Edit comment',
        placeholder: 'What was tried, what worked and why',
        save: 'Save comment',
        saving: 'Saving…',
        cancel: 'Cancel',
      },
      origin: {
        auto: 'Made by the step',
        hand: 'Set by hand',
      } satisfies Record<VersionOrigin, string>,
    },
    stale: {
      causes: {
        upstream: 'earlier result changed',
        recipe: 'recipe changed',
        edit: 'page edited',
        clear: 'history cleared',
        undo: 'change undone',
        processor: 'processor updated',
        order: 'page order changed',
        page: 'kind, content or group changed',
        stages: 'stage order changed',
      } satisfies Record<StaleReason, string>,
      unknown: 'cause unknown',
    },
    reasons: {
      atStep: (title: string, reason: string) => `${title}: ${reason}`,
      failed: (error: string) => (error === '' ? 'Failed' : `Failed: ${error}`),
      stale: 'Out of date',
      notApplied: (confidence: number | null) =>
        confidence === null ? 'Left as it was' : `Left as it was · ${confidence.toFixed(2)}`,
      lowConfidence: (confidence: number | null) =>
        confidence === null ? 'Unsure' : `Unsure · ${confidence.toFixed(2)}`,
      unsureGutter: (confidence: number | null) =>
        confidence === null
          ? 'Gutter not found for certain'
          : `Gutter not found for certain · ${confidence.toFixed(2)}`,
      narrowGutter: 'Narrow scan with a gutter in the middle',
      cutByEdge: 'Text may be cut by the edge of the scan',
      sizeDiffers: 'The text of this page differs too much in size',
      fewLines: 'Too few lines to tell how the page is bent',
      highResidual: 'Lines still bent after dewarping',
    },
    split: {
      banner: (wide: number, split: number, toCut: number) => {
        const looks =
          wide === 1
            ? '1 scan is wider than tall and looks like an open book.'
            : `${wide} scans are wider than tall and look like open books.`;
        const next =
          split === 0
            ? `Cut ${toCut === 1 ? 'it' : 'them all'} in one go, then check the cut on ${toCut === 1 ? 'it' : 'each'}.`
            : `${split} ${pluralize(split, 'is', 'are')} split already; cut the other ${toCut} the same way, then check the cut on each.`;
        return `${looks} ${next}`;
      },
      cut: (count: number) => `Split the ${count} ${pluralize(count, 'scan', 'scans')}`,
      notNow: 'Not now',
      choice: 'What this scan becomes',
      onePage: 'One page',
      twoPages: 'Two pages',
      noRecipe:
        'The stage has no recipe with the automatic split, so the choice cannot be kept. Add one in the recipes of the stage.',
      automatic: 'The automatic split decides.',
      chosen: (choice: string) => `You chose: ${choice}.`,
      auto: 'Auto',
      confirmOne: {
        title: 'Go back to one page?',
        body: 'The right page of this scan is deleted together with its work, including its number, its kind and the notes written on it. The left page becomes the whole scan again.',
        confirm: 'Go back to one page',
      },
      confirmAuto: {
        title: 'Return to the automatic split?',
        body: 'If the automatic split keeps this scan as one page, the right page is deleted together with its work, including its number, its kind and the notes written on it. The left page becomes the whole scan.',
        confirm: 'Use the automatic split',
      },
      cancel: 'Keep two pages',
    },
  },
  editors: {
    setByHand: 'Set by hand',
    auto: 'Auto',
    autoTitle: 'Go back to what the step finds by itself',
    saving: 'Saving…',
    unfit: 'The shape of this edit does not fit its editor.',
    compareOff: 'Finish setting by hand to compare the page before and after.',
    line: {
      name: 'Split line',
      start: 'Top end of the split line',
      end: 'Bottom end of the split line',
      noPicture: 'This scan has no picture to draw the cut on yet.',
      // A page without a number is named by its place in the book
      pageName: (label: string, position: number) =>
        label === '' ? `page ${position + 1}` : `p. ${label}`,
      left: (name: string | null) => (name === null ? 'Left half' : `Left · becomes ${name}`),
      right: (name: string | null) => (name === null ? 'Right half' : `Right · becomes ${name}`),
    },
    rotation: {
      name: 'Page rotation',
      handle: 'Rotation handle',
      angle: 'Angle in degrees',
      slider: 'Angle of the page',
      range: (limit: number) => ({ least: `-${limit}°`, most: `+${limit}°` }),
      zeroTitle: 'Do not turn the page',
      hint: 'Drag a handle of the axis, move the slider, or press the left and right arrows to turn the page by 0.05° until the lines of text lie along the grid.',
    },
    quad: {
      name: 'Corners of the sheet',
      corner: (corner: string) => `Corner of the sheet: ${corner}`,
    },
    rect: {
      name: 'Frame of the content',
      handle: (handle: string) => `Handle of the frame: ${handle}`,
    },
    margins: {
      name: 'Content box and margins of the page',
      handle: (handle: string) => `Handle of the content box: ${handle}`,
      side: (side: string) => `Margin of the page: ${side}`,
      alignment: {
        vertical: 'Vertical alignment',
        scan: 'Auto',
        horizontal: 'Horizontal alignment',
        top: 'Top',
        center: 'Centre',
        bottom: 'Bottom',
        inner: 'Inner',
        outer: 'Outer',
        left: 'Left',
        right: 'Right',
      },
    },
    mesh: {
      name: 'Curves of the lines',
      node: (curve: number, node: number) => `Node ${node} of the curve ${curve}`,
      valueText: (curves: number, nodes: number) => `${curves} curves of ${nodes} nodes each`,
      moreControl: 'More control',
      fewerControls: 'Fewer controls',
    },
    paper: {
      sample: 'Pick paper colour',
      protect: 'Protect ink',
      clear: 'Clean stain',
      undo: (count: number) => `Undo stroke (${count})`,
      reset: 'Use recipe colour',
      hint: 'Pick a point on unprinted paper. This page takes the colour of that pixel as its paper.',
      paint:
        'Drag over the page. Green keeps the original pixels. Red paints with the paper colour. The last stroke wins.',
      pickFailed: 'The colour of the picture could not be read. Pick the point again.',
      sampled: (colour: string) => `Paper colour of this page: ${colour}`,
    },
    regions: {
      name: 'Picture zones',
      readingOrder: 'Reading order',
      pinBlock: 'Pin block',
      pinHelp: 'Keep this correction and detect the other blocks again on every run',
      pinMore: 'Pin another block',
      pinned: 'Pinned blocks',
      unpin: 'Release block for automatic detection',
      blockType: 'Block type',
      overview: 'All blocks',
      earlier: 'Read earlier',
      later: 'Read later',
      create: 'Add a text block',
      remove: 'Delete selected block',
      blockNames: {
        caption: 'Caption',
        footnote: 'Footnote',
        formula: 'Formula',
        list_item: 'List item',
        page_footer: 'Footer',
        page_header: 'Header',
        picture: 'Picture',
        section_header: 'Heading',
        table: 'Table',
        text: 'Text',
        title: 'Title',
        document_index: 'Index',
        code: 'Code',
        checkbox_selected: 'Checked box',
        checkbox_unselected: 'Unchecked box',
        form: 'Form',
        key_value_region: 'Key and value',
        page_number: 'Page number',
        rule: 'Rule',
        ornament: 'Ornament',
      } as Record<string, string>,
      handle: (zone: number, corner: number) => `Corner ${corner} of zone ${zone}`,
      addZone: 'Add a picture',
      removeZone: 'Remove a picture',
      zones: 'Zones you drew',
      empty: 'You have drawn no zones. The pictures the step found are outlined in blue.',
      zoneName: (mode: 'add' | 'remove', index: number) =>
        `${mode === 'add' ? 'Picture' : 'Not a picture'} ${index}`,
      deleteZone: (name: string) => `Delete ${name}`,
    },
    proof: {
      loading: 'Reading the lines…',
      failed: 'The lines of this page could not be read.',
      noText:
        'This page has no text to check yet. Run the Recognition stage on it, then this stage.',
      empty: 'No text was read on this page.',
      allChecked:
        'No line of this page waits. Pick a line on the page or in the list to change it.',
      counts: (waiting: number, checked: number, lines: number) =>
        `${waiting} to check · ${checked} checked · ${lines} ${pluralize(lines, 'line', 'lines')}`,
      previous: 'Previous line to check',
      next: 'Next line to check',
      line: (number: number) => `Line ${number}`,
      states: { checked: 'Checked', waiting: 'To check', sure: 'Read for certain' },
      read: 'As read',
      suggested: 'Suggested by the model',
      given: 'Your text',
      removed: 'Removed from the text',
      text: 'Text of the line',
      textHint:
        'Type the line as the page prints it, in its own spelling, and press Enter. The field starts with the suggestion, so Enter accepts it. Alt and an arrow go to the line to check above or below. An empty line is removed from the text.',
      save: 'Save',
      accept: 'Accept the suggestion',
      keep: 'Keep as read',
      takeBack: 'Take back',
      lines: 'Lines of the page',
      stale: (count: number) =>
        `${count} ${pluralize(count, 'correction', 'corrections')} lost ${pluralize(count, 'its line', 'their lines')} when the page was read again`,
      dropStale: 'Drop',
      lost: (line: number, read: string, given: string) =>
        given === ''
          ? `Line ${line}, read as “${read}”: removed from the text`
          : `Line ${line}, read as “${read}”: your text “${given}”`,
    },
    brush: {
      name: 'Eraser brush',
      size: 'Brush size',
      sizeValue: (percent: number) => `${percent} % of the page width`,
      clear: 'Clear the brush',
      noCanvas: 'This browser cannot paint the mask of the brush.',
      noPicture: 'The browser could not save the mask of the brush.',
      strokes: (count: number) => `${count} ${pluralize(count, 'stroke', 'strokes')}`,
    },
    steps: {
      title: 'Steps of this stage',
      kinds: {
        line: 'Split line',
        rotation: 'Angle',
        split: 'Pages',
        quad: 'Sheet corners',
        rect: 'Content frame',
        mesh: 'Page curves',
        regions: 'Picture zones',
        'brush-mask': 'Eraser',
        'content-box': 'Content box',
        proof: 'Lines',
      },
      auto: 'auto',
      manual: 'by hand',
    },
  },
  recognition: {
    title: 'Text',
    region: 'The text read on this page',
    loading: 'Reading the text…',
    failed: 'The text of this page could not be read.',
    empty: 'No text was read on this page.',
    counts: (lines: number, doubtful: number, likelyWrong: number) =>
      `${lines} ${pluralize(lines, 'line', 'lines')} · ${doubtful} doubtful · ${likelyWrong} likely wrong`,
    confidence: (percent: number) => `Confidence ${percent}%`,
    leftOut: (words: number) =>
      `${words} ${pluralize(words, 'word', 'words')} on the page left out by the model. Compare the text with the page.`,
    hint: 'Click a line to light it up on the page, or click a line on the page.',
    checked: 'Checked by a person',
    suggested: (suggestion: string) => `A model suggests: ${suggestion}`,
  },
} as const;
