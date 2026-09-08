import { Link } from "react-router-dom";
import styled from "styled-components";

export default function Home() {
  return (
    <Main>
      <h1>Schedullini</h1>
      <p>
        Your degree, planned in conversation. Tell the advisor what you want —
        it builds the semesters, checks every prerequisite and requirement, and
        keeps your board in sync while you talk.
      </p>
      <BtnGroup>
        <BtnLink to="/planner">Open my planner</BtnLink>
        <BtnLinkSecondary to="/login">Sign in</BtnLinkSecondary>
      </BtnGroup>
    </Main>
  );
}

// <Link>, not a plain <a href> — an internal route change shouldn't force a full page reload
const BtnLink = styled(Link)`
  text-decoration: none;
  color: #fff;
  background-color: #cc4c04;
  border-radius: 5px;
  padding: 10px 20px;
  font-size: 14px;
  cursor: pointer;
  font-weight: 600;
  transition: all 0.2s;

  &:hover {
    box-shadow: 0 5px 20px rgba(0, 0, 0, 0.15);
    position: relative;
    transform: translateY(-2px);
  }
`;

const BtnLinkSecondary = styled(BtnLink)`
  background-color: #fff;
  color: #cc4c04;
  border: 1px solid #ff5f05;
`;

const BtnGroup = styled.div`
  display: flex;
  justify-content: center;
  gap: 30px;
  margin-top: 40px;
`;

const Main = styled.main`
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%);
  text-align: center;
  max-width: 560px;

  p {
    margin-top: 12px;
    color: #555;
    line-height: 1.5;
  }
`;
