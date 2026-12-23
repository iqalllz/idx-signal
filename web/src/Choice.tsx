import { Link } from "./router";

type Option = { name: string; to: string; current: boolean };

/** A row of choices. Each is a link, so every view has an address of its own. */
export function Choice({ label, options }: { label: string; options: Option[] }) {
  return (
    <nav className="choice" aria-label={label}>
      {options.map(({ name, to, current }) => (
        <Link key={to} to={to} current={current}>
          {name}
        </Link>
      ))}
    </nav>
  );
}
