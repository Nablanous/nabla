// A password a person picks looks like any other word, so where one can stand only these stay.
// A missing word costs a report one word. Never add a name, a season, an animal or `admin`.
const words = new Set(
  `
  a an the this that these those it its i im ive ill you youre we he she they them me my mine your
  our us his her their who whose what whats which when where why how here heres there theres thats
  and or but nor so if then than because since until unless although though whether while once twice
  both either neither each every any some all none no nope not yes yep yeah ok okay sure never ever
  always often sometimes again also too very just only even still already yet now later soon today
  yesterday tomorrow instead anyway however maybe perhaps probably actually really simply currently
  finally suddenly immediately automatically manually correctly properly exactly almost about above
  across after against ahead along among around as at away back before behind below between beyond by
  down during except for from in inside into like near of off on onto out outside over past per
  through to together toward towards under up upon via with within without is are was were be been
  being am do does did done dont doesnt didnt isnt arent wasnt werent cant cannot couldnt wont
  wouldnt shouldnt havent hasnt hadnt lets have has had having can could will would shall should may
  might must same different other another such own else lot lots much many more most less least few
  fewer enough several half whole full entire part first second third last next previous one two
  three four five six seven eight nine ten zero double single multiple long longer short shorter
  small smaller big bigger large larger tiny huge wide wider narrow high higher low lower top bottom
  left right middle center side front fast faster slow slower early late new newer old older current
  original latest recent good better best bad worse worst great nice cool perfect fine thanks thank
  please sorry hello hi hey lgtm done ready
  empty wrong blank missing required invalid hidden correct expired valid visible incorrect lost
  disabled enabled optional unset set null undefined nan true false unknown weak strong broken stuck
  gone active inactive available unavailable unsaved unchanged unlocked insecure secure safe unsafe
  plain readable unreadable editable clickable focusable readonly temporary default custom normal
  usual weird odd strange obvious impossible possible necessary unnecessary successful unsuccessful
  similar identical equal equals unique random private public shared local remote global personal
  dark light gray grey white black red green blue yellow bold italic
  accept add allow answer appear append apply approve arrive ask assume attach autofill become begin
  began believe belong block blink bother break broke bring build bump call came cancel capture
  catch cause change check choose chose chosen clear click close come commit compare complete
  confirm connect contain continue convert copy crash create cut decline decode decrypt delete deny
  denied deploy detect differ disable disappear disconnect dismiss display double download drag draw
  drop echo edit enable encode encrypt end enter erase escape exceed exist exit expect expire explain
  export expose extend fail fall fell fetch fill find finish fit fix flash flicker focus follow force
  forget forgot forgotten freeze froze frozen generate get got give gave given go goes going went
  guess handle hang happen hash help hide highlight hit hold hover ignore implement import improve
  include increase decrease indicate insert inspect install interrupt invite join jump keep kept know
  known lag launch leak leave left let lie listen load lock log login look lose make made manage mark
  mask match matter mean meant merge mention migrate miss move name need note notice obscure occur
  offer open overlap override overwrite paste pause pick place play point pop post prefill prefer
  prepare press prevent print proceed process prompt provide publish pull push put quit react read
  reach rebase receive recognize record recover redirect redo refactor refer refresh refuse register
  regenerate reject release reload remember remind remove rename render reopen reorder repeat replace
  reply report request require reset resize resolve respond restart restore resume retry return
  retype reuse reveal revert review revoke rotate run ran save saw say said scan scroll search see
  seem seen select send sent serve share ship show shown sign skip sleep spin split start stay
  stop store strip stretch submit succeed suggest summarize support swap switch sync take taken took
  talk tap tell told test think thought time throw threw thrown toggle touch track translate trigger
  trim truncate try tried turn type undo unlock unmask untouched update upgrade upload use validate
  vanish verify view visit wait wake want warn watch wipe work worked wrap write written wrote
  account action address agent alert alone animation app assistant authority backend backup application archive area argument arrow article asterisk
  attempt attention authentication authorization auto avatar badge balance banner bar basic bearer
  binding board body border bot box branch browser bubble budget bug bullet button cache calendar
  caption card caret case cell chapter char character chart chat checkbox checker client clipboard
  clock code collection color colour column command comment component computer config configuration
  confirmation conflict connector console content context control conversation cookie corner count
  counter crashlog decision delta dev exchange explicit fixture frontend gain headless itself lifetime
  live lookup manifest persist qr remain replay rewrite role route router scope sudo tenant themselves
  usable worktree expand timeout flaky ime playwright pytest radix thunderbird vitest
  credential cursor data database date day desktop detail device dialog difference digit directory
  disk document dot dropdown duration editor element email emoji entry env environment error event
  example exception expiration expiry extension eye feature field figure file filename filter folder font
  footer form format function gap generator grid group guide handler head header heading height help
  hint history host hostname hotkey hour icon id idea image inbox indicator info information input
  instance instruction integration interface internet issue item job kernel key keybinding keyboard
  keychain keyring label language layout length letter level library limit line link list loader
  location logic logo logon loop mac machine mail manager menu message meter method minute mistake
  mobile modal mode model module moment monitor month mouse network node notes notification number
  object offline online operation order output owner package padding page pair palette pane panel
  paragraph parameter parser pass passcode passkey passphrase passwd password path pattern payload
  pending pw pwd nothing something anything everything someone anyone everyone nobody
  permission phone phrase picker picture pin placeholder plan plugin policy popover popup port
  position preference prefix preview problem profile program progress project property protection
  provider proxy question queue quota quote rate reason recovery reference region regex repo
  repository requirement response result role root-cause routine row rule runtime scale schedule
  screen screenshot scrollbar second secret section selection sentence server service session setting
  setup shape sheet shell shortcut sidebar signin signout signup size slash slot software sort source
  space spacing speed spinner stack stage state statement status step storage strength string studio
  style subject success suffix symbol system tab table tag target task team template terminal text
  textbox theme thing thread tier title toast token tool toolbar toolbox tooltip total trace tray
  tree trouble turn tutorial url usage user username value variable vault version video voice
  warning way web webhook website week wheel widget width window wizard word workflow workspace year
  zoom
  boolean integer varchar char str int bool enum type interface const var let await async return
  function class null void typeof import export require process params args req res props
  aes argon2 argon2id bcrypt cipher cleartext ed25519 endpoint hmac middleware nonce pbkdf2 plaintext
  registry rsa salt schema scrypt
  account-level auth oauth sso saml ldap mfa otp totp jwt pat api sdk cli gui ui ux ui/ux db sql csv
  json yaml toml xml html css pdf png svg http https ssh ssl tls tcp udp dns ip vpn wifi usb ram cpu
  gpu os pc ai llm mcp pr ci cd qa ide npm pnpm git regex uri uuid utc kst am pm n/a etc eg ie vs
  econnrefused econnreset enoent eacces eperm etimedout eaddrinuse enotfound epipe ehostunreach
  chrome chromium firefox safari edge brave opera arc windows macos macbook linux ubuntu debian
  fedora wsl android ios ipados iphone ipad google github gitlab bitbucket slack discord notion linear
  jira figma apple microsoft outlook gmail azure aws gcp openai anthropic claude codex chatgpt gemini
  grok cursor copilot opencode antigravity kiro nabla docker kubernetes postgres postgresql mysql
  mariadb sqlite redis mongodb mongo oracle supabase firebase vercel cloudflare netlify electron react
  vite python java javascript typescript rust go golang powershell bash zsh cmd tmux vim vscode xcode
  bitwarden onepassword lastpass keepass dashlane kerberos okta stripe tailscale
  esc escape shift ctrl alt option command meta caps capslock num numlock spacebar backspace del ins
  home pageup pagedown fn faceid touchid face fingerprint biometric biometrics
  umlaut diacritic percent thinkpad hancom kakao kakaotalk naver earlier fullscreen landscape portrait pad upside
  pretendard arial helvetica roboto
  korean hangul english japanese chinese german french spanish russian arabic latin cyrillic
  opus sonnet haiku fable gpt llama qwen mistral deepseek kimi
  monday tuesday wednesday thursday friday saturday sunday january february march april june july august september
  october november december morning night
  failure delay member logout boot reboot shutdown reconnect uninstall hibernate stable beta alpha draft invitation
  average price cost sum amount constant array markdown underline subtitle graph radio slider photo audio sound
  margin square circle forward cover cutoff laggy bracket underscore colon semicolon comma dash hyphen newline
  unicode ascii feedback recommend memory battery charger cable trackpad therefore him whom
  `
    .trim()
    .split(/\s+/u),
);

const endings = [
  [/ies$/u, "y"],
  [/ied$/u, "y"],
  [/(?:es|ed|er|ing|ly|al)$/u, ""],
  [/(?:ed|ing|er|ions?)$/u, "e"],
  [/ions?$/u, ""],
  [/[sd]$/u, ""],
  [/([b-df-hj-np-tv-z])\1(?:ed|ing|er)$/u, "$1"],
] as const;

function known(word: string) {
  return (
    words.has(word) ||
    (word.length > 3 && endings.some(([ending, stem]) => words.has(word.replace(ending, stem))))
  );
}

const units = String.raw`ms|s|secs?|m|mins?|h|hrs?|d|px|pt|r?em|vh|vw|[kmgt]i?b|b|[kmg]?hz|fps|k|x|%{1,2}|°|bits?|dpi|p|p60`;
const model = String.raw`(?:claude|(?:chat)?gpt|gemini|gemma|llama|qwen|qwq|grok|deepseek|(?:mi|code|dev|mini)?stral|mixtral|phi|kimi|glm|o[1-9]|sonnet|opus|haiku|fable|codex|composer|muse)`;
const modelPart = String.raw`\d{1,3}[a-z]?|20\d{2}(?:\d{4})?|[vrqk]\d{1,2}|mini|nano|micro|small|medium|large|high|low|xhigh|max|pro|plus|ultra|flash|lite|preview|latest|exp|turbo|fast|instant|instruct|chat|it|base|thinking|reasoner|coder|code|codex|vision|audio|realtime|omni|oss|astra|sol|luna|terra|opus|sonnet|haiku|fable|sage|maverick|scout|[kms]`;
const platform = String.raw`iphone|ipad|pixel|galaxy|windows|win|macos|osx|ios|ipados|android|ubuntu|debian|fedora|node|python|py|java|jdk|php|ruby|go|deno|bun|chrome|firefox|safari|edge|electron|npm|pnpm|yarn|postgres|pg|mysql|redis|http|tls|ssl|ipv|utf|sha|md|base|oauth|usb|html|css|mp|react|vue|vite|net|wsl|bash|cuda|directx|ddr|pcie|wifi|gen|mac`;
const chord = String.raw`(?:ctrl|control|cmd|command|alt|option|opt|shift|win|super|meta|fn)`;
const shapes = new RegExp(
  "^(?:" +
    [
      // Counts up to three digits. A longer bare number can be a code.
      String.raw`\d{1,3}(?:[-~]\d{1,3})?|\d{1,3}(?:,\d{3})+|\d{1,3}(?:st|nd|rd|th|[a-z]{1,2})`,
      String.raw`\d+(?:\.\d+)?(?:${units})(?:\/s)?|\d{1,2}(?:am|pm)`,
      String.raw`v?\d+(?:\.\d+)+(?:[-+.]?(?:alpha|beta|rc|dev|pre|preview|canary|nightly|build|post)[-.]?\d{0,3}){0,2}|v\d{1,3}`,
      String.raw`\d{1,2}:\d{2}(?::\d{2}(?:[.,]\d+)?)?(?:am|pm|z)?`,
      String.raw`\d{4}-\d{2}-\d{2}(?:t\d{2}:?\d{2}(?::?\d{2}(?:[.,]\d+)?)?(?:z|[+-]\d{2}:?\d{2})?)?`,
      String.raw`\d{4}[/.]\d{1,2}[/.]\d{1,2}|\d{1,2}\/\d{1,2}(?:\/\d{2,4})?`,
      String.raw`\d{2,5}[x×]\d{2,5}|0x[\da-f]{1,16}|\d{2}h[12]|\d{4,5}(?:x3d|xtx?|[khu]?[xkfsu])`,
      String.raw`${chord}(?:[+-]${chord}){0,3}(?:[+-](?:[a-z\d]|f\d{1,2}|[a-z]{3,9})){1,2}`,
      String.raw`${model}(?:-?\d{1,3}(?:\.\d{1,3}){0,2}[a-z]?)?(?:[-_.:](?:${modelPart})){0,9}`,
      String.raw`(?:${platform})[-/]?\d{1,3}(?:[.,]\d{1,5}){0,3}(?:pro|max|plus|ultra|mini|air|se|[lb]e)?`,
      String.raw`(?:rtx|gtx|rx|es|windows|win|rfc|kb|pr-|issue-|cve-\d{4}-|aadsts|ora-)\d{3,7}(?:ti)?`,
      String.raw`x64|x86(?:[-_]64)?|arm64(?:-v8a)?|aarch64|amd64|win32|h\.26[45]|k8s|i18n|l10n|a11y`,
      String.raw`localhost(?::\d{1,5})?`,
    ].join("|") +
    ")$",
  "iu",
);
const codes =
  /^(?:[A-Z]{1,2}\d{3,5}|[A-Z]{1,3}\d{1,2}|Q[1-4]-20\d{2}|(?:ERR|HTTP\d?|SSL|TLS|SQL|NS)_[A-Z\d_]+|1Password)$/u;

/** Versions, model names, times, sizes, shortcuts and error numbers: kept in the text around a label. */
export function keptShape(word: string) {
  return shapes.test(word) || codes.test(word);
}

// `postgres123`, `IT2024` and `0312ks` have such a shape too, and people pick them. So where a label
// points, less stays. A date such as `94.03.12` is no version, and `0312ms` no time.
const amounts = new RegExp(
  "^(?:" +
    [
      String.raw`\d{1,3}(?:[-~]\d{1,3})?|\d{1,3}(?:,\d{3})+|\d{1,3}(?:st|nd|rd|th)|\d{1,2}(?:am|pm)`,
      String.raw`(?!0\d)\d{1,3}(?:\.\d+)?(?:${units})(?:\/s)?|\d{4}px|\d{3,4}p(?:60)?`,
      String.raw`\d{1,3}-(?:hour|minute|second|day|week|month|year|digit|char(?:acter)?|letter|word|bit|byte|factor|step|line|page|column|pixel|point|user|person|member)s?`,
      String.raw`(?!(?:19|20)?\d{2}\.(?:0[1-9]|1[0-2])\.(?:0[1-9]|[12]\d|3[01])$)v?\d{1,3}(?:\.\d{1,5}){1,3}(?:-(?:alpha|beta|rc|dev|nightly|canary)[-.]?\d{0,3})?|v\d{1,3}`,
      String.raw`\d{1,2}:\d{2}(?::\d{2})?(?:am|pm|z)?|\d{2,5}[x×]\d{2,5}|0x[\da-f]{1,16}`,
      String.raw`(?:${chord}[+-]){1,3}(?:\d|f\d{1,2})`,
      String.raw`sha-?\d{1,3}|md[45]|[hrep]s(?:256|384|512)|base(?:32|58|64|85)|utf-?(?:8|16|32)|aes-?\d{3}(?:-?(?:gcm|cbc|ctr))?|rsa-?\d{4}`,
      String.raw`x64|x86(?:[-_]64)?|arm64(?:-v8a)?|aarch64|amd64|win32|h\.26[45]|k8s|i18n|l10n|a11y|localhost:\d{1,5}|\d{2}h[12]`,
    ].join("|") +
    ")$",
  "iu",
);
const products = new RegExp(
  "^(?:" +
    [
      String.raw`(?:${platform})[-/]?\d{1,2}(?:[.,]\d{1,5}){0,3}(?:pro|max|plus|ultra|mini|air|se|[lb]e)?`,
      String.raw`(?:chrome|chromium|firefox|safari|edge|opera)[-/]?\d{3}(?:\.\d{1,5}){0,3}|1password`,
      String.raw`https?[-/]?[1-5]\d{2}`,
      String.raw`${model}(?:-?\d{1,2}(?:\.\d{1,2})?[a-z]?)?(?:[-_.:](?!\d{3}(?![\da-z]))(?:${modelPart})){0,9}`,
      String.raw`20\d{2}-\d{2}-\d{2}(?:t\d{2}:?\d{2}(?::?\d{2}(?:[.,]\d+)?)?(?:z|[+-]\d{2}:?\d{2})?)?|q[1-4]-20\d{2}`,
      String.raw`e(?:rr)?-?\d{3,5}|(?:err|http\d?|ssl|tls|sql|ns)_[a-z\d_]+|(?:rtx|gtx|rx)-?\d{3,4}(?:ti)?`,
      String.raw`kb\d{6,7}|aadsts\d{4,7}|ora-\d{5}|rfc-?\d{3,5}|(?:pr|issue)-\d{1,6}|cve-\d{4}-\d{3,7}`,
    ].join("|") +
    ")$",
  "iu",
);

// `1225ms` can be a birthday with initials, `1200ms` and `1024MB` cannot.
const bigAmount =
  /^(?:\d{4,6}(?:[KMGT]i?B|[KMG]?Hz)|(?!(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[a-z])\d{4,5}(?:ms|px|[kmgt]b|[kmg]?hz|fps|dpi)|[1-9]\d{0,2}0{3}(?:ms|px))$/u;

/** What can stand behind `password is` without being one: a length, a size, a time, a version. */
export function amount(word: string) {
  return amounts.test(word) || bigAmount.test(word) || words.has(word.toLowerCase());
}

/** `Windows11`, `gpt-5.2`, `E1023`: what a sentence can name beside a password. */
export function product(word: string) {
  return products.test(word);
}

const loud = new Set(
  `
  wrong right correct incorrect valid invalid gone missing lost fine ok okay good bad great perfect nice cool awesome
  awful weird strange urgent important same different weak strong short long slow fast old new empty blank null
  here there now again always never everywhere twice today yesterday please help thanks thank you yes yep yeah no nope
  sure done wow stop wait look see sorry finally really too also back out off
  work works fail fails break breaks broke broken crash crashes hang hangs freeze freezes frozen expires disappears
  vanishes keeps stays shows hidden stolen forgotten forgot reset manager error errors bug bugs issue issues problem
  problems question questions field dialog box prompt window screen page sync login
  `
    .trim()
    .split(/\s+/u),
);

/** `wrong!!`, `works!!`, `rejected!!`: a sentence that shouts, not a password as `hello!!` is. */
export function shouted(word: string) {
  const plain = word.toLowerCase();
  return loud.has(plain) || (plain.length > 6 && /(?:ed|ing|ble|less|ly|ful|ent)$/u.test(plain));
}

/** One of the words above, or a compound of them such as `sign-in` or `5-hour`. */
export function knownWord(word: string) {
  const plain = word.toLowerCase().replace(/['’]/gu, "");
  if (known(plain)) return true;
  const parts = plain.split(/[-_/.]/u);
  if (parts.length < 2 || !/[a-z]/u.test(plain)) return false;
  // `maple-river-42` is what people pick, `step-2` is not. One number goes with one word.
  const numbers = parts.filter((part) => /^\d{1,3}$/u.test(part)).length;
  return (
    parts.every((part) => part === "" || known(part) || /^\d{1,3}$/u.test(part)) &&
    (numbers === 0 || parts.length === 2)
  );
}
