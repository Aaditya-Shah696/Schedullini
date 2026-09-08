// controlled: `show` is the single source of truth, never mirrored into local state.

import type { ChangeEvent } from "react";
import styled from "styled-components";

interface Props {
  show: boolean;
  setShow: (state: boolean) => void;
  message: string;
}

export default function ToggleSwitch({ show, message, setShow }: Props) {
  const handleChange = (e: ChangeEvent<HTMLInputElement>) => {
    setShow(e.target.checked);
  };

  return (
    <Label>
      <span>Show {message}</span>
      <SwitchWrap>
        <Input checked={show} type="checkbox" onChange={handleChange} />
        <Switch />
      </SwitchWrap>
    </Label>
  );
}

const Label = styled.label`
  display: flex;
  align-items: center;
  gap: 20px;
  cursor: pointer;
  font-size: 14px;
`;

const SwitchWrap = styled.div`
  position: relative;
  width: 40px;
  height: 18px;
`;

const Switch = styled.div`
  position: absolute;
  inset: 0;
  background: #b3b3b3;
  border-radius: 32px;
  transition: 300ms all;
  pointer-events: none; /* clicks land on the input stacked above this */

  &:before {
    transition: 300ms all;
    content: "";
    position: absolute;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    top: 2px;
    left: 2px;
    background: white;
  }
`;

const Input = styled.input`
  /* visually hidden, not display:none — display:none drops it from the
     accessibility tree (unreachable by Tab/screen reader); this keeps it
     focusable/clickable while the Switch div underneath renders the visual */
  position: absolute;
  inset: 0;
  margin: 0;
  width: 100%;
  height: 100%;
  opacity: 0;
  cursor: pointer;

  &:checked + ${Switch} {
    background: #ff5f05;

    &:before {
      transform: translateX(22px);
    }
  }

  &:focus-visible + ${Switch} {
    outline: 2px solid #1b6bd8;
    outline-offset: 2px;
  }
`;
