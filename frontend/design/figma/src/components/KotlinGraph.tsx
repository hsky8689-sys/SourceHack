import { PointerEvent, WheelEvent, useCallback, useEffect, useRef, useState } from 'react';

interface GraphNode {
  id: string;
  label: string;
  sublabel: string;
  x: number;
  y: number;
  r: number;
  accent: string;
  isPrimary?: boolean;
}

interface GraphEdge {
  from: string;
  to: string;
}

type PanMachineState = 'IDLE' | 'DRAGGING' | 'SNAPPING_BACK';

const MIN_VISIBLE_NODES = 3;
const MIN_ZOOM = 0.5;
const MAX_ZOOM = 2.4;
const ZOOM_STEP = 0.22;

// World-space coordinates centered around (0, 0) for clean pan/zoom math
const NODES: GraphNode[] = [
  { id: 'println', label: 'println(Any?)', sublabel: 'kotlin.io · entry point', x: 0, y: 0, r: 22, accent: '#7F52FF', isPrimary: true },
  { id: 'print', label: 'print(Any?)', sublabel: 'writes without newline', x: -195, y: -70, r: 15, accent: '#9B72FF' },
  { id: 'println-empty', label: 'println()', sublabel: 'line separator only', x: -180, y: 85, r: 14, accent: '#9B72FF' },
  { id: 'tostring', label: 'Any?.toString()', sublabel: 'null → "null"', x: 0, y: -125, r: 15, accent: '#38BDF8' },
  { id: 'unit', label: 'Unit', sublabel: 'return type', x: 0, y: 125, r: 12, accent: '#94A3B8' },
  { id: 'stdout', label: 'stdout', sublabel: 'standard output stream', x: 205, y: -60, r: 16, accent: '#34D399' },
  { id: 'newline', label: 'LineSeparator', sublabel: '\\n or \\r\\n', x: 195, y: 90, r: 14, accent: '#F472B6' },

  // JVM / Output cluster (right)
  { id: 'system-out', label: 'System.out', sublabel: 'JVM PrintStream', x: 385, y: -135, r: 14, accent: '#34D399' },
  { id: 'printstream', label: 'PrintStream', sublabel: 'java.io.PrintStream', x: 560, y: -185, r: 13, accent: '#34D399' },
  { id: 'buffered-writer', label: 'BufferedWriter', sublabel: 'buffered char output', x: 565, y: -45, r: 13, accent: '#2DD4BF' },
  { id: 'console-log', label: 'console.log', sublabel: 'Kotlin/JS target', x: 395, y: 20, r: 14, accent: '#FBBF24' },
  { id: 'wasm-console', label: 'WasmConsole', sublabel: 'Kotlin/Wasm stdout', x: 565, y: 95, r: 12, accent: '#FBBF24' },
  { id: 'native-stdio', label: 'fprintf(stdout)', sublabel: 'Kotlin/Native C IO', x: 375, y: 165, r: 13, accent: '#F472B6' },
  { id: 'stderr', label: 'System.err', sublabel: 'error stream', x: 385, y: -255, r: 12, accent: '#FB7185' },

  // Stdin / IO siblings (left)
  { id: 'readln', label: 'readln()', sublabel: 'kotlin.io · stdin', x: -375, y: -5, r: 15, accent: '#A78BFA' },
  { id: 'readln-null', label: 'readlnOrNull()', sublabel: 'nullable stdin read', x: -545, y: -95, r: 13, accent: '#A78BFA' },
  { id: 'stdin', label: 'System.in', sublabel: 'standard input stream', x: -555, y: 45, r: 13, accent: '#818CF8' },
  { id: 'buffered-reader', label: 'BufferedReader', sublabel: 'line-buffered reader', x: -380, y: 155, r: 13, accent: '#818CF8' },
  { id: 'scanner', label: 'Scanner', sublabel: 'tokenized input', x: -545, y: 175, r: 12, accent: '#60A5FA' },

  // Formatting & Types cluster (top / bottom)
  { id: 'string-builder', label: 'StringBuilder', sublabel: 'mutable char sequence', x: -175, y: -225, r: 13, accent: '#38BDF8' },
  { id: 'char-sequence', label: 'CharSequence', sublabel: 'kotlin.CharSequence', x: 15, y: -260, r: 13, accent: '#38BDF8' },
  { id: 'char-array', label: 'CharArray', sublabel: 'primitive overload', x: 190, y: -220, r: 13, accent: '#38BDF8' },
  { id: 'primitives', label: 'Int / Boolean', sublabel: 'unboxed JVM overloads', x: -170, y: 225, r: 13, accent: '#94A3B8' },
  { id: 'flush', label: 'flush()', sublabel: 'flushes output buffer', x: 185, y: 230, r: 12, accent: '#34D399' },
];

const EDGES: GraphEdge[] = [
  { from: 'println', to: 'print' },
  { from: 'println', to: 'println-empty' },
  { from: 'println', to: 'tostring' },
  { from: 'println', to: 'stdout' },
  { from: 'println', to: 'newline' },
  { from: 'println', to: 'unit' },
  { from: 'println', to: 'primitives' },
  { from: 'print', to: 'readln' },
  { from: 'print', to: 'tostring' },
  { from: 'print', to: 'string-builder' },
  { from: 'println-empty', to: 'readln' },
  { from: 'println-empty', to: 'newline' },
  { from: 'println-empty', to: 'primitives' },
  { from: 'tostring', to: 'string-builder' },
  { from: 'tostring', to: 'char-sequence' },
  { from: 'tostring', to: 'char-array' },
  { from: 'char-sequence', to: 'char-array' },
  { from: 'char-sequence', to: 'string-builder' },
  { from: 'stdout', to: 'system-out' },
  { from: 'stdout', to: 'console-log' },
  { from: 'stdout', to: 'native-stdio' },
  { from: 'stdout', to: 'buffered-writer' },
  { from: 'system-out', to: 'printstream' },
  { from: 'system-out', to: 'stderr' },
  { from: 'system-out', to: 'buffered-writer' },
  { from: 'console-log', to: 'wasm-console' },
  { from: 'newline', to: 'console-log' },
  { from: 'newline', to: 'native-stdio' },
  { from: 'newline', to: 'flush' },
  { from: 'native-stdio', to: 'flush' },
  { from: 'readln', to: 'readln-null' },
  { from: 'readln', to: 'stdin' },
  { from: 'readln', to: 'buffered-reader' },
  { from: 'buffered-reader', to: 'scanner' },
  { from: 'stdin', to: 'scanner' },
];

export default function KotlinGraph() {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [hoveredId, setHoveredId] = useState<string | null>(null);

  // Camera & state machine
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [committedPan, setCommittedPan] = useState({ x: 0, y: 0 });
  const [zoom, setZoom] = useState(1);
  const [machineState, setMachineState] = useState<PanMachineState>('IDLE');
  const [boundaryWarning, setBoundaryWarning] = useState(false);
  const [visibleCount, setVisibleCount] = useState<number>(NODES.length);

  const dragStartRef = useRef<{
    pointerId: number;
    startX: number;
    startY: number;
    originPanX: number;
    originPanY: number;
  } | null>(null);
  const snapTimerRef = useRef<number | null>(null);
  const warningTimerRef = useRef<number | null>(null);

  const nodeMap = new Map(NODES.map((n) => [n.id, n]));
  const hoveredNode = hoveredId ? nodeMap.get(hoveredId) ?? null : null;

  // Count how many nodes are currently inside the graph container's viewport
  const countVisibleNodes = useCallback(
    (candidatePan: { x: number; y: number }, candidateZoom: number) => {
      const el = containerRef.current;
      if (!el) return NODES.length;
      const { width, height } = el.getBoundingClientRect();
      if (width === 0 || height === 0) return NODES.length;

      let count = 0;
      for (const node of NODES) {
        const sx = width / 2 + candidatePan.x + node.x * candidateZoom;
        const sy = height / 2 + candidatePan.y + node.y * candidateZoom;
        if (sx >= 0 && sx <= width && sy >= 0 && sy <= height) {
          count += 1;
        }
      }
      return count;
    },
    [],
  );

  useEffect(() => {
    setVisibleCount(countVisibleNodes(pan, zoom));
  }, [pan, zoom, countVisibleNodes]);

  useEffect(() => {
    const handleResize = () => {
      setVisibleCount(countVisibleNodes(pan, zoom));
    };
    window.addEventListener('resize', handleResize);
    return () => window.removeEventListener('resize', handleResize);
  }, [pan, zoom, countVisibleNodes]);

  const triggerSnapBack = useCallback(() => {
    setMachineState('SNAPPING_BACK');
    setPan(committedPan);
    setBoundaryWarning(true);

    if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current);
    if (warningTimerRef.current) window.clearTimeout(warningTimerRef.current);

    snapTimerRef.current = window.setTimeout(() => {
      setMachineState('IDLE');
    }, 380);
    warningTimerRef.current = window.setTimeout(() => {
      setBoundaryWarning(false);
    }, 1500);
  }, [committedPan]);

  const handlePointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0) return;
    // Ignore clicks on zoom buttons
    if ((e.target as HTMLElement).closest('button')) return;

    if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current);
    e.currentTarget.setPointerCapture(e.pointerId);
    dragStartRef.current = {
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      originPanX: pan.x,
      originPanY: pan.y,
    };
    setMachineState('DRAGGING');
  };

  const handlePointerMove = (e: PointerEvent<HTMLDivElement>) => {
    const drag = dragStartRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;

    const nextPan = {
      x: drag.originPanX + (e.clientX - drag.startX),
      y: drag.originPanY + (e.clientY - drag.startY),
    };
    setPan(nextPan);
  };

  const finishDrag = (e: PointerEvent<HTMLDivElement>) => {
    const drag = dragStartRef.current;
    if (!drag || drag.pointerId !== e.pointerId) return;
    dragStartRef.current = null;

    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId);
    }

    const remaining = countVisibleNodes(pan, zoom);
    if (remaining >= MIN_VISIBLE_NODES) {
      setCommittedPan(pan);
      setMachineState('IDLE');
      setBoundaryWarning(false);
    } else {
      triggerSnapBack();
    }
  };

  const applyZoom = (delta: number) => {
    setZoom((prev) => {
      const next = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, +(prev + delta).toFixed(2)));
      return next;
    });
  };

  const handleWheel = (e: WheelEvent<HTMLDivElement>) => {
    e.preventDefault();
    const delta = e.deltaY < 0 ? 0.12 : -0.12;
    applyZoom(delta);
  };

  const handleResetView = () => {
    setMachineState('SNAPPING_BACK');
    setPan({ x: 0, y: 0 });
    setCommittedPan({ x: 0, y: 0 });
    setZoom(1);
    setBoundaryWarning(false);
    if (snapTimerRef.current) window.clearTimeout(snapTimerRef.current);
    snapTimerRef.current = window.setTimeout(() => {
      setMachineState('IDLE');
    }, 380);
  };

  const isEdgeHighlighted = (edge: GraphEdge) =>
    hoveredId !== null && (edge.from === hoveredId || edge.to === hoveredId);

  const isNodeConnected = (id: string) => {
    if (!hoveredId) return false;
    if (id === hoveredId) return true;
    return EDGES.some(
      (e) =>
        (e.from === hoveredId && e.to === id) ||
        (e.to === hoveredId && e.from === id),
    );
  };

  return (
    <div
      ref={containerRef}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={finishDrag}
      onPointerCancel={finishDrag}
      onWheel={handleWheel}
      className={`relative w-full h-full bg-[#0B0F17] text-slate-100 select-none overflow-hidden touch-none ${
        machineState === 'DRAGGING' ? 'cursor-grabbing' : 'cursor-grab'
      }`}
      style={{
        backgroundImage:
          'radial-gradient(rgba(148, 163, 184, 0.14) 0.65px, transparent 0.65px)',
        backgroundSize: `${20 * zoom}px ${20 * zoom}px`,
        backgroundPosition: `calc(50% + ${pan.x}px) calc(50% + ${pan.y}px)`,
      }}
    >
      {/* Top HUD */}
      <div className="relative z-10 flex items-center justify-between px-6 pt-4 pointer-events-none">
        <div className="flex items-center gap-2.5 text-xs font-mono text-slate-400">
          <span className="inline-block w-2 h-2 rounded-full bg-[#7F52FF] shadow-[0_0_8px_#7F52FF]" />
          <span>kotlin.io · call &amp; stream graph</span>
          <span className="hidden sm:inline-block px-2 py-0.5 rounded bg-slate-800/80 text-slate-300 border border-slate-700/60">
            {visibleCount} visible
          </span>
        </div>

        <div className="text-xs font-mono text-slate-400 transition-opacity duration-300">
          {boundaryWarning ? (
            <span className="text-amber-300">
              Keep at least {MIN_VISIBLE_NODES} nodes in view
            </span>
          ) : hoveredNode ? (
            <span className="text-slate-200">
              <span className="text-[#A78BFA]">{hoveredNode.label}</span>
              {' — '}
              {hoveredNode.sublabel}
            </span>
          ) : (
            <span>Drag to pan · Scroll to zoom</span>
          )}
        </div>
      </div>

      {/* Pan & Zoom Camera Layer centered in the viewport */}
      <div
        className="absolute inset-0 flex items-center justify-center pointer-events-none"
      >
        <div
          style={{
            transform: `translate3d(${pan.x}px, ${pan.y}px, 0) scale(${zoom})`,
            transformOrigin: 'center center',
            transition:
              machineState === 'DRAGGING'
                ? 'none'
                : 'transform 380ms cubic-bezier(0.22, 1, 0.36, 1)',
          }}
          className="pointer-events-auto"
        >
          <svg
            viewBox="-640 -310 1280 620"
            width={1280}
            height={620}
            className="overflow-visible"
            role="img"
            aria-label="Interactive pannable and zoomable graph of Kotlin println relationships"
          >
            <defs>
              <filter id="node-glow" x="-50%" y="-50%" width="200%" height="200%">
                <feGaussianBlur stdDeviation="6" result="blur" />
                <feMerge>
                  <feMergeNode in="blur" />
                  <feMergeNode in="SourceGraphic" />
                </feMerge>
              </filter>
            </defs>

            {/* Edges */}
            <g>
              {EDGES.map((edge) => {
                const from = nodeMap.get(edge.from);
                const to = nodeMap.get(edge.to);
                if (!from || !to) return null;
                const active = isEdgeHighlighted(edge);
                const dimmed = hoveredId !== null && !active;

                return (
                  <line
                    key={`${edge.from}-${edge.to}`}
                    x1={from.x}
                    y1={from.y}
                    x2={to.x}
                    y2={to.y}
                    stroke={active ? '#A78BFA' : '#334155'}
                    strokeWidth={active ? 2.4 : 1.25}
                    strokeOpacity={dimmed ? 0.25 : active ? 0.95 : 0.65}
                    strokeDasharray={active ? undefined : '4 4'}
                    style={{
                      transition:
                        'stroke 420ms cubic-bezier(0.22, 1, 0.36, 1), stroke-width 420ms cubic-bezier(0.22, 1, 0.36, 1), stroke-opacity 420ms cubic-bezier(0.22, 1, 0.36, 1)',
                    }}
                  />
                );
              })}
            </g>

            {/* Nodes */}
            <g>
              {NODES.map((node) => {
                const isHovered = hoveredId === node.id;
                const connected = isNodeConnected(node.id);
                const dimmed = hoveredId !== null && !connected;

                return (
                  <g
                    key={node.id}
                    transform={`translate(${node.x}, ${node.y})`}
                    onMouseEnter={() => setHoveredId(node.id)}
                    onMouseLeave={() => setHoveredId(null)}
                    className="cursor-pointer"
                    style={{
                      opacity: dimmed ? 0.42 : 1,
                      transition: 'opacity 420ms cubic-bezier(0.22, 1, 0.36, 1)',
                    }}
                  >
                    <g
                      style={{
                        transform: isHovered ? 'scale(1.38)' : 'scale(1)',
                        transformOrigin: '0px 0px',
                        transition:
                          'transform 450ms cubic-bezier(0.22, 1, 0.36, 1)',
                      }}
                    >
                      <circle
                        r={node.r + 6}
                        fill={node.accent}
                        fillOpacity={isHovered ? 0.22 : node.isPrimary ? 0.12 : 0}
                        style={{
                          transition:
                            'fill-opacity 420ms cubic-bezier(0.22, 1, 0.36, 1)',
                        }}
                      />

                      <circle
                        r={node.r}
                        fill={node.isPrimary ? '#1E1B4B' : '#111827'}
                        stroke={
                          isHovered || connected ? node.accent : '#475569'
                        }
                        strokeWidth={isHovered ? 2.5 : node.isPrimary ? 2.2 : 1.5}
                        filter={isHovered ? 'url(#node-glow)' : undefined}
                        style={{
                          transition:
                            'stroke 420ms cubic-bezier(0.22, 1, 0.36, 1), stroke-width 420ms cubic-bezier(0.22, 1, 0.36, 1)',
                        }}
                      />

                      <circle
                        r={node.isPrimary ? 3 : 2.1}
                        cy={-node.r + 6.5}
                        fill={node.accent}
                        fillOpacity={0.9}
                      />

                      <text
                        y={node.r + 15}
                        textAnchor="middle"
                        fill={isHovered ? '#F8FAFC' : '#CBD5E1'}
                        fontSize={node.isPrimary ? 13 : 11.5}
                        fontWeight={isHovered || node.isPrimary ? 600 : 500}
                        fontFamily="var(--font-mono)"
                        className="pointer-events-none"
                        style={{
                          transition:
                            'fill 420ms cubic-bezier(0.22, 1, 0.36, 1)',
                        }}
                      >
                        {node.label}
                      </text>
                    </g>
                  </g>
                );
              })}
            </g>
          </svg>
        </div>
      </div>

      {/* Zoom controls (bottom-right) */}
      <div className="absolute bottom-4 right-5 z-20 flex items-center gap-1.5 rounded-xl bg-slate-900/85 backdrop-blur-md border border-slate-700/70 p-1 shadow-lg">
        <button
          type="button"
          onClick={() => applyZoom(-ZOOM_STEP)}
          disabled={zoom <= MIN_ZOOM}
          aria-label="Zoom out"
          className="w-7 h-7 flex items-center justify-center rounded-lg text-slate-200 hover:bg-slate-800 disabled:opacity-40 disabled:pointer-events-none transition-colors cursor-pointer font-mono text-sm"
        >
          −
        </button>
        <span className="px-1.5 text-[11px] font-mono text-slate-300 min-w-[42px] text-center">
          {Math.round(zoom * 100)}%
        </span>
        <button
          type="button"
          onClick={() => applyZoom(ZOOM_STEP)}
          disabled={zoom >= MAX_ZOOM}
          aria-label="Zoom in"
          className="w-7 h-7 flex items-center justify-center rounded-lg text-slate-200 hover:bg-slate-800 disabled:opacity-40 disabled:pointer-events-none transition-colors cursor-pointer font-mono text-sm"
        >
          +
        </button>
        <div className="w-px h-4 bg-slate-700/80 mx-0.5" />
        <button
          type="button"
          onClick={handleResetView}
          aria-label="Reset graph position and zoom"
          className="px-2 h-7 flex items-center justify-center rounded-lg text-[11px] font-mono text-slate-300 hover:text-white hover:bg-slate-800 transition-colors cursor-pointer"
        >
          Reset
        </button>
      </div>
    </div>
  );
}
