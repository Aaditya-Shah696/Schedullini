// Course search modal — searches via GET /api/catalog/courses (not direct Supabase reads).

import { useEffect, useRef, useState } from "react";
import styled from "styled-components";

import { ApiError, api } from "../../api/client";
import type { CourseCardData } from "../../api/types";
import { useModalBehavior } from "../../hooks/useModalBehavior";

interface Props {
  term: string;
  onClose: () => void;
  onAdd: (code: string, term: string) => void;
}

export default function AddCourseModal({ term, onClose, onAdd }: Props) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<CourseCardData[]>([]);
  const [loading, setLoading] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalBehavior(dialogRef, onClose);

  useEffect(() => {
    // results cleared in onChange, not here — avoids a setState-in-effect cascade
    if (query.trim().length < 2) return;
    const handle = window.setTimeout(async () => {
      setLoading(true);
      setSearchError(null);
      try {
        const data = await api.get<{ courses: CourseCardData[] }>(
          `/api/catalog/courses?q=${encodeURIComponent(query.trim())}&limit=12`,
        );
        setResults(data.courses);
      } catch (e) {
        setResults([]);
        setSearchError(e instanceof ApiError ? e.message : "Search failed — try again.");
      } finally {
        setLoading(false);
      }
    }, 250);
    return () => window.clearTimeout(handle);
  }, [query]);

  return (
    <Overlay onClick={onClose}>
      <Modal
        ref={dialogRef}
        onClick={(e) => e.stopPropagation()}
        data-cy="add-course-modal"
        role="dialog"
        aria-modal="true"
        aria-label={`Add a course to ${term}`}
        tabIndex={-1}
      >
        <Header>
          <h2>Add a course to {term}</h2>
          <CloseBtn onClick={onClose} aria-label="Close">
            ×
          </CloseBtn>
        </Header>
        <SearchInput
          placeholder="Search by code or title — e.g. CS 225"
          value={query}
          onChange={(e) => {
            const value = e.target.value;
            setQuery(value);
            if (value.trim().length < 2) setResults([]);
          }}
          data-cy="course-search"
        />
        <Results tabIndex={0}>
          {loading && <Hint>Searching…</Hint>}
          {searchError && <ErrorHint role="alert">{searchError}</ErrorHint>}
          {!loading && !searchError && query.length >= 2 && results.length === 0 && <Hint>No matches.</Hint>}
          {results.map((course) => (
            <ResultRow key={course.code} onClick={() => onAdd(course.code, term)} data-cy="course-result">
              <div>
                <Code>{course.code}</Code>
                <Title>{course.title}</Title>
              </div>
              <Credits>{course.credits ?? "?"} cr</Credits>
            </ResultRow>
          ))}
        </Results>
      </Modal>
    </Overlay>
  );
}

const Overlay = styled.div`
  width: 100vw;
  height: 100vh;
  position: fixed;
  top: 0;
  left: 0;
  background-color: rgba(0, 0, 0, 0.7);
  display: grid;
  place-items: center;
  z-index: 40;
`;

const Modal = styled.div`
  width: 480px;
  max-height: 70vh;
  background: #fff;
  border-radius: 8px;
  padding: 20px;
  display: flex;
  flex-direction: column;
  gap: 14px;
`;

const Header = styled.div`
  display: flex;
  justify-content: space-between;
  align-items: center;

  h2 {
    font-size: 18px;
  }
`;

const CloseBtn = styled.button`
  border: none;
  background: transparent;
  font-size: 22px;
  cursor: pointer;
  color: #666;
`;

const SearchInput = styled.input`
  padding: 10px 12px;
  border: 1px solid #ccc;
  border-radius: 5px;
  font-size: 14px;
  font-family: inherit;
`;

const Results = styled.div`
  overflow-y: auto;
  display: flex;
  flex-direction: column;
`;

const ResultRow = styled.button`
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 10px 8px;
  border: none;
  border-bottom: 1px solid #eee;
  background: transparent;
  cursor: pointer;
  text-align: left;
  font-family: inherit;

  &:hover {
    background: #f4f7fb;
  }
`;

const Code = styled.div`
  font-weight: 600;
  font-size: 14px;
`;

const Title = styled.div`
  font-size: 12px;
  color: #555;
`;

const Credits = styled.div`
  font-size: 12px;
  color: #fff;
  background: #cc4c04;
  border-radius: 4px;
  padding: 2px 8px;
  font-weight: 600;
`;

const Hint = styled.div`
  color: #727272;
  font-size: 13px;
  padding: 8px;
`;

const ErrorHint = styled.div`
  color: #b32222;
  background: #fdeaea;
  border-radius: 5px;
  font-size: 13px;
  padding: 8px;
`;
