// Module augmentation so `props.theme` in every styled-component is typed as
// AppTheme instead of the library's default empty DefaultTheme.
import "styled-components";
import type { AppTheme } from "./theme";

declare module "styled-components" {
  // eslint-disable-next-line @typescript-eslint/no-empty-object-type
  export interface DefaultTheme extends AppTheme {}
}
