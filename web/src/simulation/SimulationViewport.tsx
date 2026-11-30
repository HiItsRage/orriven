import { Line, OrbitControls } from "@react-three/drei";
import { Canvas, useFrame } from "@react-three/fiber";
import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ComponentRef,
  type MutableRefObject,
} from "react";
import * as THREE from "three";
import type { ThemeMode } from "../types/orriven";
import { Simulation2DCanvas } from "./Simulation2DCanvas";
import { SimulationCustomHud } from "./SimulationCustomHud";
import { SimulationHud } from "./SimulationHud";
import {
  SimulationEntitiesLayer,
  SimulationEnvironmentLayer,
  SimulationInteractionBeams,
  deriveSimulationState,
  isVolumetricEnvironment,
  resolveFrameSnapshot,
} from "./SimulationWorld";
import type {
  SimControlPayload,
  SimPerturbPayload,
  SimulationEventLike,
} from "./types";

interface SimLabelTarget {
  id: string;
  actorId?: string;
  yOffset?: number;
  priority?: number;
  position: [number, number, number];
}

function createSimGlowTexture(): THREE.CanvasTexture | null {
  if (typeof document === "undefined") return null;
  const size = 128;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;
  const grad = ctx.createRadialGradient(
    size / 2,
    size / 2,
    0,
    size / 2,
    size / 2,
    size / 2
  );
  grad.addColorStop(0, "rgba(255,255,255,1)");
  grad.addColorStop(0.28, "rgba(255,255,255,0.52)");
  grad.addColorStop(0.62, "rgba(255,255,255,0.12)");
  grad.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, size, size);
  const tex = new THREE.CanvasTexture(canvas);
  tex.needsUpdate = true;
  return tex;
}

function SimLabelProjector({
  targets,
  labelRefs,
  actorLivePosRef,
  controlsRef,
  followOrriven,
}: {
  targets: SimLabelTarget[];
  labelRefs: MutableRefObject<Record<string, HTMLDivElement | null>>;
  actorLivePosRef: MutableRefObject<Map<string, THREE.Vector3>>;
  controlsRef: MutableRefObject<ComponentRef<typeof OrbitControls> | null>;
  followOrriven: boolean;
}) {
  const vec = useMemo(() => new THREE.Vector3(), []);

  useFrame(({ camera, size }, delta) => {
    if (followOrriven && controlsRef.current) {
      const ovPos = actorLivePosRef.current.get("orriven");
      if (ovPos) {
        controlsRef.current.target.lerp(ovPos, Math.min(1, delta * 4.5));
        controlsRef.current.update();
      }
    }

    for (const target of targets) {
      const el = labelRefs.current[target.id];
      if (!el) continue;
      const liveActor = target.actorId
        ? actorLivePosRef.current.get(target.actorId)
        : undefined;
      if (liveActor) {
        vec.set(liveActor.x, liveActor.y + (target.yOffset ?? 0), liveActor.z);
      } else {
        vec.set(target.position[0], target.position[1], target.position[2]);
      }
      const dist = camera.position.distanceTo(vec);
      vec.project(camera);
      if (vec.z > 1 || vec.z < -1) {
        el.style.opacity = "0";
        continue;
      }
      const scale = Math.min(1, Math.max(0.76, 8.2 / Math.max(4.0, dist)));
      const rawX = (vec.x * 0.5 + 0.5) * size.width;
      const rawY = (-vec.y * 0.5 + 0.5) * size.height;
      const x = Math.min(Math.max(rawX, 56), Math.max(56, size.width - 56));
      const y = Math.min(Math.max(rawY, 22), Math.max(22, size.height - 22));
      el.style.opacity = "1";
      el.style.transform = `translate3d(${x.toFixed(1)}px, ${y.toFixed(
        1
      )}px, 0) translate(-50%, -50%) scale(${scale.toFixed(3)})`;
    }
  });

  return null;
}

function SimOverseerBeacon({
  position,
  accentColor,
  glowTexture,
  actorLivePosRef,
  selected,
  onSelect,
}: {
  position: [number, number, number];
  accentColor: string;
  glowTexture: THREE.CanvasTexture | null;
  actorLivePosRef: MutableRefObject<Map<string, THREE.Vector3>>;
  selected: boolean;
  onSelect: () => void;
}) {
  const groupRef = useRef<THREE.Group>(null);
  const coreRef = useRef<THREE.Mesh>(null);
  const ringRef = useRef<THREE.Mesh>(null);

  useFrame(({ clock }, delta) => {
    const t = clock.elapsedTime;
    if (groupRef.current) {
      groupRef.current.position.set(
        position[0],
        position[1] + Math.sin(t * 1.4) * 0.08,
        position[2]
      );
      actorLivePosRef.current.set("orriven", groupRef.current.position.clone());
    }
    if (coreRef.current) {
      coreRef.current.rotation.y += delta * 0.65;
      coreRef.current.rotation.x = Math.sin(t * 0.7) * 0.14;
    }
    if (ringRef.current) {
      ringRef.current.rotation.z -= delta * 0.4;
    }
  });

  return (
    <group
      ref={groupRef}
      position={position}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      <mesh ref={coreRef}>
        <octahedronGeometry args={[0.26, 0]} />
        <meshStandardMaterial
          color="#e07038"
          emissive="#e07038"
          emissiveIntensity={selected ? 0.95 : 0.6}
          roughness={0.25}
          metalness={0.35}
        />
      </mesh>
      <mesh ref={ringRef} rotation={[Math.PI / 2, 0, 0]}>
        <torusGeometry args={[0.42, 0.018, 8, 36]} />
        <meshBasicMaterial
          color={accentColor || "#2ec4b6"}
          transparent
          opacity={0.75}
        />
      </mesh>
      {glowTexture && (
        <sprite scale={[1.35, 1.35, 1]} renderOrder={4}>
          <spriteMaterial
            map={glowTexture}
            color="#e07038"
            transparent
            opacity={0.32}
            blending={THREE.AdditiveBlending}
            depthWrite={false}
          />
        </sprite>
      )}
    </group>
  );
}

export interface SimulationViewportProps {
  events: SimulationEventLike[];
  themeMode: ThemeMode;
  viewModeOverride?: "2d" | "3d" | "hybrid";
  showLabels?: boolean;
  controlBusy: boolean;
  runBusy?: boolean;
  onControlSimulation: (payload: SimControlPayload) => Promise<void> | void;
  onPerturbSimulation?: (payload: SimPerturbPayload) => Promise<void> | void;
}

export function SimulationViewport({
  events,
  themeMode,
  viewModeOverride,
  showLabels = true,
  controlBusy,
  runBusy = false,
  onControlSimulation,
  onPerturbSimulation,
}: SimulationViewportProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [playing, setPlaying] = useState(true);
  const [manualAutoStep, setManualAutoStep] = useState<boolean | null>(null);
  const [simSpeed, setSimSpeed] = useState(1);
  const [manualFrameIdx, setManualFrameIdx] = useState<number | null>(null);
  const [followOrriven, setFollowOrriven] = useState(false);
  const [showHeatmap, setShowHeatmap] = useState(true);
  const [sandboxTool, setSandboxTool] = useState<"inspect" | "spawn" | "pulse">(
    "inspect"
  );

  const labelRefs = useRef<Record<string, HTMLDivElement | null>>({});
  const actorLivePosRef = useRef<Map<string, THREE.Vector3>>(new Map());
  const controlsRef = useRef<ComponentRef<typeof OrbitControls> | null>(null);

  const glowTexture = useMemo(() => createSimGlowTexture(), []);
  useEffect(() => {
    return () => {
      glowTexture?.dispose();
    };
  }, [glowTexture]);

  const simState = useMemo(() => deriveSimulationState(events), [events]);

  useEffect(() => {
    if (playing && simState.frames.length > 0) {
      setManualFrameIdx(null);
    }
  }, [playing, simState.frames.length]);

  const activeFrameIdx =
    manualFrameIdx !== null && simState.frames.length > 0
      ? Math.max(0, Math.min(manualFrameIdx, simState.frames.length - 1))
      : Math.max(0, simState.frames.length - 1);

  const frameSnapshot = useMemo(
    () => resolveFrameSnapshot(simState, activeFrameIdx),
    [simState, activeFrameIdx]
  );

  const displayEnv = frameSnapshot.environment ?? simState.environment;
  const chromeCfg = displayEnv?.custom_hud?.chrome;
  const autoStep = manualAutoStep ?? (chromeCfg?.auto_step ?? true);

  useEffect(() => {
    if (
      !displayEnv ||
      !playing ||
      !autoStep ||
      controlBusy ||
      runBusy ||
      manualFrameIdx !== null ||
      simState.frames.length === 0
    ) {
      return;
    }
    const baseMs = chromeCfg?.step_interval_ms ?? 1100;
    const delayMs = Math.max(250, Math.round(baseMs / Math.max(0.25, simSpeed)));
    const timer = window.setTimeout(() => {
      void onControlSimulation({
        action: "step",
        ticks: chromeCfg?.step_ticks ?? 1,
      });
    }, delayMs);
    return () => {
      window.clearTimeout(timer);
    };
  }, [
    displayEnv,
    playing,
    autoStep,
    controlBusy,
    runBusy,
    manualFrameIdx,
    simState.frames.length,
    chromeCfg?.step_interval_ms,
    chromeCfg?.step_ticks,
    simSpeed,
    onControlSimulation,
  ]);

  const simFeedItems = useMemo(
    () =>
      [...events]
        .filter(
          (e) =>
            e.event_type === "simulation_environment" ||
            e.event_type === "simulation_step" ||
            e.event_type === "simulation_finding"
        )
        .reverse()
        .slice(0, 48),
    [events]
  );

  const isVolumetric = isVolumetricEnvironment(displayEnv);
  const arenaRx =
    displayEnv?.scene_rx ?? displayEnv?.floor_radius ?? 6.5;
  const arenaRz =
    displayEnv?.scene_rz ?? displayEnv?.floor_radius ?? 6.5;
  const envRadius = Math.max(arenaRx, arenaRz);
  const bgHex = displayEnv?.background || (themeMode === "light" ? "#eef1f4" : "#0b0d12");

  const interactionFallbackPositions = useMemo(() => {
    const merged = new Map<string, [number, number, number]>();
    merged.set("orriven", [0, isVolumetric ? 2.6 : 2.0, -Math.min(envRadius, 9.5) * 0.9]);
    for (const ent of frameSnapshot.entities) {
      merged.set(ent.id, [
        ent.x,
        isVolumetric ? ent.y || 0 : -0.64 + (ent.y || 0),
        ent.z,
      ]);
    }
    return merged;
  }, [envRadius, frameSnapshot.entities, isVolumetric]);

  const orrivenBasePos = useMemo<[number, number, number]>(
    () => [0, isVolumetric ? 2.6 : 2.0, -(Math.min(envRadius, 9.5) * 0.92)],
    [envRadius, isVolumetric]
  );

  const overseerFocusTarget = useMemo<[number, number, number] | null>(() => {
    if (frameSnapshot.entities.length > 0) {
      const lead = frameSnapshot.entities[0];
      return [
        lead.x,
        isVolumetric ? lead.y || 0 : -0.6 + (lead.y || 0),
        lead.z,
      ];
    }
    return [0, isVolumetric ? 0 : -0.55, 0];
  }, [frameSnapshot.entities, isVolumetric]);

  const labelTargets = useMemo<SimLabelTarget[]>(() => {
    const targets: SimLabelTarget[] = [
      {
        id: "orriven",
        actorId: "orriven",
        yOffset: -0.78,
        priority: 0,
        position: [orrivenBasePos[0], orrivenBasePos[1] - 0.78, orrivenBasePos[2]],
      },
    ];
    if (displayEnv) {
      for (const z of displayEnv.zones) {
        targets.push({
          id: `zone:${z.id}`,
          priority: 2,
          position: [
            z.x,
            isVolumetric ? (z.y || 0) + 0.15 : -0.58 + (z.y || 0),
            z.z,
          ],
        });
      }
    }
    for (const ent of frameSnapshot.entities.slice(0, 14)) {
      if (!ent.label) continue;
      const eKey = `entity:${ent.id}`;
      const ey = isVolumetric ? (ent.y || 0) + 0.25 : -0.38 + (ent.y || 0);
      targets.push({
        id: eKey,
        actorId: ent.id,
        yOffset: 0.24,
        priority: selectedId === eKey ? 0 : 3,
        position: [ent.x, ey, ent.z],
      });
    }
    return targets;
  }, [
    frameSnapshot.entities,
    isVolumetric,
    orrivenBasePos,
    selectedId,
    displayEnv,
  ]);

  const activeViewMode = viewModeOverride ?? displayEnv?.view_mode ?? "3d";
  const show3D = activeViewMode === "3d" || activeViewMode === "hybrid";
  const show2D = activeViewMode === "2d" || activeViewMode === "hybrid";
  const selectedEntityId = selectedId?.startsWith("entity:") ? selectedId.slice(7) : null;
  const selectedEntity = selectedEntityId
    ? frameSnapshot.entities.find((ent) => ent.id === selectedEntityId) ?? null
    : null;

  const handle2DWorldClick = (wx: number, wz: number) => {
    if (sandboxTool === "spawn") {
      void onControlSimulation({
        action: "spawn",
        x: wx,
        y: 0.1,
        z: wz,
        kind: displayEnv?.default_actor_kind || "particle",
      });
    } else if (sandboxTool === "pulse") {
      void onControlSimulation({
        action: "brush_field",
        x: wx,
        z: wz,
        delta: 0.55,
      });
    }
  };

  return (
    <div
      data-testid="simulation-viewport"
      className="relative flex h-full w-full flex-col overflow-hidden bg-[var(--bg-canvas)] md:flex-row"
    >
      {show3D && displayEnv && (
        <div className={`relative min-h-0 min-w-0 ${show2D ? "h-1/2 flex-1 border-b border-[var(--border-hairline)] md:h-full md:border-r md:border-b-0" : "h-full w-full"}`}>
          <Canvas
            dpr={[1, 1.5]}
            gl={{
              antialias: true,
              powerPreference: "high-performance",
              alpha: false,
              toneMapping: THREE.NoToneMapping,
            }}
            camera={{ position: [5.5, 4.1, 6.4], fov: 42 }}
            onPointerMissed={() => setSelectedId(null)}
          >
            <color attach="background" args={[bgHex]} />
            <fog
              attach="fog"
              args={[
                bgHex,
                Math.max(14, envRadius * 2.15),
                Math.max(42, envRadius * 4.8),
              ]}
            />

            <ambientLight intensity={themeMode === "light" ? 1.15 : 1.05} />
            <hemisphereLight
              args={["#fff0e0", "#222836", themeMode === "light" ? 0.45 : 0.75]}
            />
            <directionalLight position={[5, 8, 5]} intensity={0.75} color="#fff4e8" />
            <pointLight
              position={[0, 0.5, 0]}
              intensity={0.85}
              decay={1.5}
              distance={9}
              color={displayEnv?.accent_color ?? "#e07038"}
            />

            <SimLabelProjector
              targets={labelTargets}
              labelRefs={labelRefs}
              actorLivePosRef={actorLivePosRef}
              controlsRef={controlsRef}
              followOrriven={followOrriven}
            />

            {displayEnv && (
              <SimulationEnvironmentLayer
                env={displayEnv}
                themeMode={themeMode}
                glowTexture={glowTexture}
                fieldGrid={frameSnapshot.fieldGrid}
                showHeatmap={showHeatmap}
                onTerrainClick={
                  sandboxTool !== "inspect"
                    ? ([cx, cy, cz]) => {
                        if (sandboxTool === "spawn") {
                          void onControlSimulation({
                            action: "spawn",
                            x: cx,
                            y: isVolumetric ? cy : 0.1,
                            z: cz,
                            kind:
                              displayEnv?.default_actor_kind ||
                              "particle",
                          });
                        } else if (sandboxTool === "pulse") {
                          void onControlSimulation({
                            action: "brush_field",
                            x: cx,
                            z: cz,
                            delta: 0.55,
                          });
                        }
                      }
                    : undefined
                }
              />
            )}

            <SimOverseerBeacon
              position={orrivenBasePos}
              accentColor={displayEnv?.accent_color ?? "#2ec4b6"}
              glowTexture={glowTexture}
              actorLivePosRef={actorLivePosRef}
              selected={selectedId === "orriven"}
              onSelect={() => setSelectedId("orriven")}
            />

            {overseerFocusTarget && (
              <Line
                points={[orrivenBasePos, overseerFocusTarget]}
                color="#2ec4b6"
                dashed
                dashSize={0.22}
                gapSize={0.14}
                transparent
                opacity={0.38}
                lineWidth={1}
              />
            )}

            <SimulationEntitiesLayer
              entities={frameSnapshot.entities}
              env={displayEnv}
              playing={playing}
              volumetric={isVolumetric}
              arenaRx={arenaRx}
              arenaRz={arenaRz}
              selectedEntityId={selectedEntityId}
              onSelectEntity={(entId) => setSelectedId(`entity:${entId}`)}
              actorLivePosRef={actorLivePosRef}
            />

            <SimulationInteractionBeams
              interactions={frameSnapshot.interactions}
              actorLivePosRef={actorLivePosRef}
              fallbackPositions={interactionFallbackPositions}
            />

            <OrbitControls
              ref={controlsRef}
              enableDamping
              dampingFactor={0.07}
              minDistance={3.0}
              maxDistance={Math.max(28, envRadius * 3.2)}
              maxPolarAngle={Math.PI * 0.48}
            />
          </Canvas>

          {/* Screen-projected Entity & Zone Labels */}
          <div className="pointer-events-none absolute inset-0 overflow-hidden">
            {(showLabels || selectedId === "orriven") && (
              <div
                ref={(el) => {
                  labelRefs.current.orriven = el;
                }}
                style={{ opacity: 0 }}
                onClick={() => setSelectedId("orriven")}
                className="mono pointer-events-auto absolute left-0 top-0 z-20 flex cursor-pointer items-center gap-1.5 rounded border border-[var(--accent-border)] bg-[var(--bg-panel)]/90 px-2 py-0.5 text-[10px] font-medium whitespace-nowrap text-[var(--text-primary)] backdrop-blur-xs"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-[#e07038]" />
                <span>Orriven Overseer</span>
              </div>
            )}

            {showLabels &&
              displayEnv?.zones.map((z) => {
                const zKey = `zone:${z.id}`;
                return (
                  <div
                    key={zKey}
                    ref={(el) => {
                      labelRefs.current[zKey] = el;
                    }}
                    style={{ opacity: 0 }}
                    className="mono absolute left-0 top-0 z-10 flex items-center gap-1 rounded border border-[var(--border-hairline)] bg-[var(--bg-canvas)]/75 px-1.5 py-0.5 text-[9.5px] whitespace-nowrap text-[var(--text-secondary)] backdrop-blur-xs"
                  >
                    <span
                      className="h-1.5 w-1.5 rounded-full"
                      style={{ backgroundColor: z.color || "#2ec4b6" }}
                    />
                    <span>{z.label}</span>
                  </div>
                );
              })}

            {frameSnapshot.entities.slice(0, 14).map((ent) => {
              if (!ent.label) return null;
              const eKey = `entity:${ent.id}`;
              const isSel = selectedId === eKey;
              if (!showLabels && !isSel) return null;
              return (
                <div
                  key={eKey}
                  ref={(el) => {
                    labelRefs.current[eKey] = el;
                  }}
                  style={{ opacity: 0 }}
                  onClick={() => setSelectedId(eKey)}
                  className={`mono pointer-events-auto absolute left-0 top-0 flex cursor-pointer items-center gap-1 rounded border px-1.5 py-0.5 text-[9px] whitespace-nowrap backdrop-blur-xs transition-colors ${
                    isSel
                      ? "z-30 border-[var(--accent)] bg-[var(--bg-panel)] text-[var(--text-primary)]"
                      : "z-10 border-[var(--border-hairline)] bg-[var(--bg-canvas)]/80 text-[var(--text-secondary)] hover:border-[var(--accent-border)]"
                  }`}
                >
                  <span
                    className="h-1.5 w-1.5 rounded-full"
                    style={{ backgroundColor: ent.color || "#2ec4b6" }}
                  />
                  <span>{ent.label}</span>
                </div>
              );
            })}
          </div>
        </div>
      )}

      {show2D && displayEnv && (
        <div className={`relative min-h-0 min-w-0 ${show3D ? "h-1/2 flex-1 md:h-full" : "h-full w-full"}`}>
          <Simulation2DCanvas
            themeMode={themeMode}
            env={displayEnv}
            entities={frameSnapshot.entities}
            interactions={frameSnapshot.interactions}
            fieldGrid={frameSnapshot.fieldGrid}
            frameDraw2D={frameSnapshot.currentFrame?.draw_2d}
            arenaRx={arenaRx}
            arenaRz={arenaRz}
            playing={playing}
            showLabels={showLabels}
            selectedEntityId={selectedEntityId}
            sandboxTool={sandboxTool}
            onSelectEntity={(entId) => setSelectedId(`entity:${entId}`)}
            onCanvasClickWorld={handle2DWorldClick}
          />
        </div>
      )}

      <SimulationCustomHud
        customHud={displayEnv?.custom_hud}
        parameters={displayEnv?.parameters ?? {}}
        metrics={frameSnapshot.metrics}
        environmentState={displayEnv?.environment_state}
        selectedEntity={selectedEntity}
        controlBusy={controlBusy}
        onRunSimControl={(payload) => {
          void onControlSimulation(payload);
        }}
      />

      <SimulationHud
        isSimulating={Boolean(displayEnv)}
        simState={simState}
        environmentOverride={displayEnv}
        frameSnapshot={frameSnapshot}
        activeFrameIdx={activeFrameIdx}
        simFeedItems={simFeedItems}
        selectedId={selectedId}
        playing={playing}
        onTogglePlay={() => setPlaying((p) => !p)}
        autoStep={autoStep}
        onToggleAutoStep={() => setManualAutoStep(!autoStep)}
        isScrubbingHistory={manualFrameIdx !== null && simState.frames.length > 0 && activeFrameIdx < simState.frames.length - 1}
        onJumpToLive={() => setManualFrameIdx(null)}
        followOrriven={followOrriven}
        onToggleFollow={() => setFollowOrriven((f) => !f)}
        simSpeed={simSpeed}
        onCycleSpeed={() =>
          setSimSpeed((s) => (s === 1 ? 2 : s === 2 ? 0.5 : 1))
        }
        onScrubFrame={setManualFrameIdx}
        showHeatmap={showHeatmap}
        onToggleHeatmap={() => setShowHeatmap((v) => !v)}
        sandboxTool={sandboxTool}
        onCycleSandboxTool={() =>
          setSandboxTool((m) =>
            m === "inspect" ? "spawn" : m === "spawn" ? "pulse" : "inspect"
          )
        }
        controlBusy={controlBusy}
        onRunSimControl={(payload) => {
          void onControlSimulation(payload);
        }}
        hasControlHandler={true}
        onPerturbSimulation={onPerturbSimulation}
      />
    </div>
  );
}
