import { useEffect, useMemo, useRef, useState } from "react";
import { useFrame } from "@react-three/fiber";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { OBJLoader } from "three/examples/jsm/loaders/OBJLoader.js";
import type { SimAssetBlueprint, SimMeshPartSpec, SimVector2DPartSpec } from "./types";

const MODEL_CACHE = new Map<string, Promise<THREE.Object3D>>();
const TEXTURE_CACHE = new Map<string, Promise<THREE.Texture>>();

export interface VisualSpecInput {
  asset_id?: string;
  asset?: string;
  kind?: string;
  shape?: string;
  model_url?: string;
  sprite_url?: string;
  texture_url?: string;
  mesh_parts?: SimMeshPartSpec[];
  vector_2d?: SimVector2DPartSpec[];
  color?: string;
  scale?: number;
}

export interface ResolvedVisualSpec {
  assetId?: string;
  modelUrl?: string;
  spriteUrl?: string;
  textureUrl?: string;
  color: string;
  scale: number;
  meshParts?: SimMeshPartSpec[];
  vector2d?: SimVector2DPartSpec[];
}

function isUrlLike(value: unknown): value is string {
  if (typeof value !== "string") return false;
  const trimmed = value.trim();
  return (
    trimmed.startsWith("/") ||
    trimmed.startsWith("http://") ||
    trimmed.startsWith("https://") ||
    trimmed.startsWith("data:") ||
    trimmed.includes("/") ||
    /\.(gltf|glb|obj|png|jpg|jpeg|webp|svg)(\?.*)?$/i.test(trimmed)
  );
}

/**
 * Resolve effective 3D/2D visual appearance from an item and the world `asset_catalog`,
 * preserving user-uploaded `model_url`/`sprite_url` while allowing rules or catalog mutations to evolve look.
 */
export function resolveVisualSpec(
  item: VisualSpecInput,
  assetCatalog?: Record<string, SimAssetBlueprint> | null
): ResolvedVisualSpec {
  const explicitAssetId =
    item.asset_id ||
    (typeof item.asset === "string" && assetCatalog?.[item.asset] ? item.asset : undefined);
  const catalogBp =
    (explicitAssetId ? assetCatalog?.[explicitAssetId] : undefined) ??
    (!explicitAssetId && item.kind ? assetCatalog?.[item.kind] : undefined) ??
    (!explicitAssetId && item.shape ? assetCatalog?.[item.shape] : undefined);
  const parentBp = catalogBp?.parent_asset_id ? assetCatalog?.[catalogBp.parent_asset_id] : undefined;

  const assetUrlFallback = isUrlLike(item.asset) ? item.asset : undefined;
  const isImageAssetUrl =
    assetUrlFallback && /\.(png|jpg|jpeg|webp|svg|gif)(\?.*)?$/i.test(assetUrlFallback);

  const modelUrl =
    item.model_url ||
    catalogBp?.model_url ||
    parentBp?.model_url ||
    (!isImageAssetUrl ? assetUrlFallback : undefined);
  const spriteUrl =
    item.sprite_url ||
    catalogBp?.sprite_url ||
    parentBp?.sprite_url ||
    (isImageAssetUrl ? assetUrlFallback : undefined);
  const textureUrl = item.texture_url || catalogBp?.texture_url || parentBp?.texture_url;

  const meshParts =
    (item.mesh_parts && item.mesh_parts.length > 0 ? item.mesh_parts : undefined) ??
    (catalogBp?.mesh_parts && catalogBp.mesh_parts.length > 0 ? catalogBp.mesh_parts : undefined) ??
    (parentBp?.mesh_parts && parentBp.mesh_parts.length > 0 ? parentBp.mesh_parts : undefined);

  const vector2d =
    (item.vector_2d && item.vector_2d.length > 0 ? item.vector_2d : undefined) ??
    (catalogBp?.vector_2d && catalogBp.vector_2d.length > 0 ? catalogBp.vector_2d : undefined) ??
    (parentBp?.vector_2d && parentBp.vector_2d.length > 0 ? parentBp.vector_2d : undefined);

  const color = item.color || catalogBp?.color || parentBp?.color || "#2ec4b6";
  const itemScale = typeof item.scale === "number" && Number.isFinite(item.scale) ? item.scale : 1;
  const bpScale =
    typeof catalogBp?.scale === "number" && Number.isFinite(catalogBp.scale) ? catalogBp.scale : 1;
  const scale = explicitAssetId && item.scale === 1 && bpScale !== 1 ? bpScale : itemScale;

  return {
    assetId: explicitAssetId || catalogBp?.asset_id,
    modelUrl,
    spriteUrl,
    textureUrl,
    color,
    scale,
    meshParts,
    vector2d,
  };
}

function loadCachedModel(url: string): Promise<THREE.Object3D> {
  const existing = MODEL_CACHE.get(url);
  if (existing) return existing;

  const lower = url.toLowerCase().split("?")[0];
  const promise = new Promise<THREE.Object3D>((resolve, reject) => {
    if (lower.endsWith(".obj")) {
      const loader = new OBJLoader();
      loader.load(
        url,
        (obj) => resolve(obj),
        undefined,
        (err) => {
          MODEL_CACHE.delete(url);
          reject(err);
        }
      );
      return;
    }

    const loader = new GLTFLoader();
    loader.load(
      url,
      (gltf) => resolve(gltf.scene || new THREE.Group()),
      undefined,
      (err) => {
        MODEL_CACHE.delete(url);
        reject(err);
      }
    );
  });

  MODEL_CACHE.set(url, promise);
  return promise;
}

function loadCachedTexture(url: string): Promise<THREE.Texture> {
  const existing = TEXTURE_CACHE.get(url);
  if (existing) return existing;

  const promise = new Promise<THREE.Texture>((resolve, reject) => {
    const loader = new THREE.TextureLoader();
    loader.load(
      url,
      (tex) => {
        tex.colorSpace = THREE.SRGBColorSpace;
        resolve(tex);
      },
      undefined,
      (err) => {
        TEXTURE_CACHE.delete(url);
        reject(err);
      }
    );
  });

  TEXTURE_CACHE.set(url, promise);
  return promise;
}

function useOptionalTexture(url?: string): THREE.Texture | null {
  const [texture, setTexture] = useState<THREE.Texture | null>(null);
  useEffect(() => {
    if (!url) {
      setTexture(null);
      return;
    }
    let cancelled = false;
    loadCachedTexture(url)
      .then((tex) => {
        if (!cancelled) setTexture(tex);
      })
      .catch(() => {
        if (!cancelled) setTexture(null);
      });
    return () => {
      cancelled = true;
    };
  }, [url]);
  return texture;
}

/** Fit an arbitrary uploaded GLTF/OBJ scene cleanly inside a standardized unit extent and ground Y=0. */
export function normalizeUploadedModel(raw: THREE.Object3D, targetScale = 1): THREE.Group {
  const wrapper = new THREE.Group();
  const clone = raw.clone(true);
  const box = new THREE.Box3().setFromObject(clone);
  const size = new THREE.Vector3();
  const center = new THREE.Vector3();
  box.getSize(size);
  box.getCenter(center);

  const maxDim = Math.max(size.x, size.y, size.z, 0.001);
  const fit = (0.72 * Math.max(0.15, targetScale)) / maxDim;
  clone.scale.multiplyScalar(fit);
  clone.position.set(-center.x * fit, -box.min.y * fit, -center.z * fit);

  clone.traverse((child) => {
    if ((child as THREE.Mesh).isMesh) {
      const mesh = child as THREE.Mesh;
      mesh.castShadow = true;
      mesh.receiveShadow = true;
    }
  });
  wrapper.add(clone);
  return wrapper;
}

export function SimulationCustomModel({
  url,
  scale = 1,
  color = "#2ec4b6",
  tintColor,
}: {
  url: string;
  scale?: number;
  color?: string;
  tintColor?: string;
}) {
  const [rawScene, setRawScene] = useState<THREE.Object3D | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setFailed(false);
    loadCachedModel(url)
      .then((scene) => {
        if (!cancelled) setRawScene(scene);
      })
      .catch(() => {
        if (!cancelled) {
          setRawScene(null);
          setFailed(true);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [url]);

  const normalized = useMemo(() => {
    if (!rawScene) return null;
    const group = normalizeUploadedModel(rawScene, scale);
    const clonedMaterials: THREE.Material[] = [];
    const applyTint = tintColor ? new THREE.Color(tintColor) : null;
    const isObj = url.toLowerCase().split("?")[0].endsWith(".obj");
    group.traverse((child) => {
      if (!(child as THREE.Mesh).isMesh) return;
      const mesh = child as THREE.Mesh;
      if (isObj && !mesh.material) {
        const mat = new THREE.MeshStandardMaterial({ color: tintColor || color, roughness: 0.45, metalness: 0.12 });
        mesh.material = mat;
        clonedMaterials.push(mat);
      } else if (applyTint && mesh.material) {
        const applyToMat = (mat: THREE.Material) => {
          const cloned = mat.clone();
          if ("color" in cloned && (cloned as THREE.MeshStandardMaterial).color) {
            (cloned as THREE.MeshStandardMaterial).color.lerp(applyTint, 0.55);
          }
          clonedMaterials.push(cloned);
          return cloned;
        };
        mesh.material = Array.isArray(mesh.material)
          ? mesh.material.map(applyToMat)
          : applyToMat(mesh.material);
      }
    });
    return { group, clonedMaterials };
  }, [rawScene, scale, tintColor, color, url]);

  useEffect(() => {
    return () => {
      normalized?.clonedMaterials.forEach((m) => m.dispose());
    };
  }, [normalized]);

  if (normalized) {
    return <primitive object={normalized.group} />;
  }
  if (failed) {
    return (
      <mesh position={[0, 0.22 * scale, 0]} castShadow>
        <octahedronGeometry args={[0.18 * scale, 0]} />
        <meshStandardMaterial color={color} wireframe />
      </mesh>
    );
  }
  return (
    <mesh position={[0, 0.18 * scale, 0]}>
      <octahedronGeometry args={[0.14 * scale, 0]} />
      <meshStandardMaterial color={color} opacity={0.45} transparent />
    </mesh>
  );
}

export function SimulationSpriteEntity({
  url,
  scale = 1,
  color = "#ffffff",
}: {
  url: string;
  scale?: number;
  color?: string;
}) {
  const texture = useOptionalTexture(url);
  if (!texture) {
    return (
      <mesh position={[0, 0.22 * scale, 0]}>
        <sphereGeometry args={[0.14 * scale, 12, 10]} />
        <meshStandardMaterial color={color} opacity={0.45} transparent />
      </mesh>
    );
  }
  const s = 0.65 * Math.max(0.2, scale);
  return (
    <sprite position={[0, s * 0.52, 0]} scale={[s, s, 1]}>
      <spriteMaterial map={texture} color={color} transparent alphaTest={0.05} />
    </sprite>
  );
}

function toVec3(val: [number, number, number] | number | undefined, fallback: [number, number, number]): [number, number, number] {
  if (typeof val === "number" && Number.isFinite(val)) return [val, val, val];
  if (Array.isArray(val) && val.length >= 3) {
    return [Number(val[0]) || 0, Number(val[1]) || 0, Number(val[2]) || 0];
  }
  return fallback;
}

function buildPolygonGeometry(points: number[][], depth = 0.18): THREE.BufferGeometry | null {
  if (points.length < 3) return null;
  const shape = new THREE.Shape();
  shape.moveTo(points[0][0], -points[0][1]);
  for (let i = 1; i < points.length; i += 1) {
    shape.lineTo(points[i][0], -points[i][1]);
  }
  shape.closePath();
  const geo = new THREE.ExtrudeGeometry(shape, {
    depth: Math.max(0.02, depth),
    bevelEnabled: false,
    steps: 1,
  });
  geo.rotateX(-Math.PI / 2);
  geo.translate(0, -Math.max(0.02, depth) * 0.5, 0);
  geo.computeVertexNormals();
  return geo;
}

function buildTubeGeometry(points: number[][], radius = 0.05): THREE.BufferGeometry | null {
  if (points.length < 2) return null;
  const curvePts = points.map((p) =>
    p.length >= 3
      ? new THREE.Vector3(Number(p[0]) || 0, Number(p[1]) || 0, Number(p[2]) || 0)
      : new THREE.Vector3(Number(p[0]) || 0, 0, Number(p[1]) || 0)
  );
  const curve = new THREE.CatmullRomCurve3(curvePts);
  return new THREE.TubeGeometry(curve, Math.max(12, curvePts.length * 6), Math.max(0.008, radius), 10, false);
}

function ProceduralMeshPart({
  part,
  baseColor,
  playing,
  castShadow,
  receiveShadow,
}: {
  part: SimMeshPartSpec;
  baseColor: string;
  playing: boolean;
  castShadow: boolean;
  receiveShadow: boolean;
}) {
  const meshRef = useRef<THREE.Mesh>(null);
  const phaseRef = useRef(0);
  const basePos = useMemo<[number, number, number]>(() => toVec3(part.pos, [0, 0, 0]), [part.pos]);
  const baseRot = useMemo<[number, number, number]>(() => toVec3(part.rot, [0, 0, 0]), [part.rot]);
  const baseScale = useMemo<[number, number, number]>(() => toVec3(part.scale, [1, 1, 1]), [part.scale]);
  const texture = useOptionalTexture(part.texture_url);

  const customGeo = useMemo(() => {
    if (part.shape === "polygon" && Array.isArray(part.points)) {
      return buildPolygonGeometry(part.points, part.depth ?? 0.18);
    }
    if (part.shape === "tube" && Array.isArray(part.points)) {
      return buildTubeGeometry(part.points, part.radius ?? part.args?.[0] ?? 0.05);
    }
    return null;
  }, [part.shape, part.points, part.depth, part.radius, part.args]);

  useEffect(() => {
    return () => {
      customGeo?.dispose();
    };
  }, [customGeo]);

  useFrame((_, delta) => {
    const mesh = meshRef.current;
    if (!mesh || !playing) return;
    const anim = part.animate || "none";
    if (anim === "none") return;
    const speed = part.anim_speed ?? 1;
    phaseRef.current += Math.min(delta, 0.05) * speed;
    const t = phaseRef.current;

    if (anim === "spin_y") {
      mesh.rotation.y += Math.min(delta, 0.05) * speed * 1.8;
    } else if (anim === "spin_x") {
      mesh.rotation.x += Math.min(delta, 0.05) * speed * 1.8;
    } else if (anim === "spin_z") {
      mesh.rotation.z += Math.min(delta, 0.05) * speed * 1.8;
    } else if (anim === "bob") {
      mesh.position.y = basePos[1] + Math.sin(t * 2.6) * 0.06;
    } else if (anim === "pulse") {
      const s = 1 + Math.sin(t * 3.0) * 0.12;
      mesh.scale.set(baseScale[0] * s, baseScale[1] * s, baseScale[2] * s);
    } else if (anim === "flap_l") {
      mesh.rotation.z = baseRot[2] + Math.sin(t * 5.2) * 0.45;
    } else if (anim === "flap_r") {
      mesh.rotation.z = baseRot[2] - Math.sin(t * 5.2) * 0.45;
    } else if (anim === "stride_l") {
      mesh.rotation.x = baseRot[0] + Math.sin(t * 4.5) * 0.42;
    } else if (anim === "stride_r") {
      mesh.rotation.x = baseRot[0] - Math.sin(t * 4.5) * 0.42;
    } else if (anim === "orbit") {
      const r = Math.hypot(basePos[0], basePos[2]) || 0.25;
      const a0 = Math.atan2(basePos[2], basePos[0]);
      mesh.position.x = Math.cos(a0 + t * 1.6) * r;
      mesh.position.z = Math.sin(a0 + t * 1.6) * r;
    }
  });

  const args = part.args ?? [];
  const opacity = part.opacity ?? 1;
  const color = part.color || baseColor;

  return (
    <mesh
      ref={meshRef}
      position={basePos}
      rotation={baseRot}
      scale={baseScale}
      castShadow={castShadow}
      receiveShadow={receiveShadow}
      geometry={customGeo ?? undefined}
    >
      {!customGeo && (
        <>
          {part.shape === "sphere" && <sphereGeometry args={[args[0] ?? 0.22, args[1] ?? 18, args[2] ?? 14]} />}
          {part.shape === "cylinder" && (
            <cylinderGeometry args={[args[0] ?? 0.16, args[1] ?? (args[0] ?? 0.16), args[2] ?? 0.45, args[3] ?? 16]} />
          )}
          {part.shape === "cone" && <coneGeometry args={[args[0] ?? 0.2, args[1] ?? 0.45, args[2] ?? 16]} />}
          {part.shape === "torus" && <torusGeometry args={[args[0] ?? 0.26, args[1] ?? 0.05, args[2] ?? 12, args[3] ?? 24]} />}
          {part.shape === "octahedron" && <octahedronGeometry args={[args[0] ?? 0.25, args[1] ?? 0]} />}
          {part.shape === "dodecahedron" && <dodecahedronGeometry args={[args[0] ?? 0.22, args[1] ?? 0]} />}
          {part.shape === "icosahedron" && <icosahedronGeometry args={[args[0] ?? 0.22, args[1] ?? 0]} />}
          {part.shape === "ring" && <ringGeometry args={[args[0] ?? 0.16, args[1] ?? 0.26, args[2] ?? 24]} />}
          {part.shape === "capsule" && <capsuleGeometry args={[args[0] ?? 0.14, args[1] ?? 0.28, args[2] ?? 6, args[3] ?? 12]} />}
          {part.shape === "plane" && <planeGeometry args={[args[0] ?? 0.4, args[1] ?? 0.4]} />}
          {(part.shape === "box" || part.shape === "polygon" || part.shape === "tube") && (
            <boxGeometry args={[args[0] ?? 0.36, args[1] ?? 0.36, args[2] ?? 0.36]} />
          )}
        </>
      )}
      <meshStandardMaterial
        color={color}
        map={texture ?? undefined}
        emissive={part.emissive || "#000000"}
        emissiveIntensity={part.emissive ? (part.emissive_intensity ?? 0.35) : 0}
        opacity={opacity}
        transparent={opacity < 1}
        roughness={part.roughness ?? 0.48}
        metalness={part.metalness ?? 0.14}
        wireframe={Boolean(part.wireframe)}
        side={part.double_side ? THREE.DoubleSide : THREE.FrontSide}
      />
    </mesh>
  );
}

/**
 * Multi-part procedural 3D asset renderer driven entirely by structured `mesh_parts` blueprints.
 */
export function ProceduralBlueprintMesh({
  parts,
  baseColor = "#2ec4b6",
  scale = 1,
  playing = true,
  castShadow = true,
  receiveShadow = true,
}: {
  parts: SimMeshPartSpec[];
  baseColor?: string;
  scale?: number;
  playing?: boolean;
  castShadow?: boolean;
  receiveShadow?: boolean;
}) {
  return (
    <group scale={[scale, scale, scale]}>
      {parts.map((part, idx) => (
        <ProceduralMeshPart
          key={part.id || `${part.shape}_${idx}`}
          part={part}
          baseColor={baseColor}
          playing={playing}
          castShadow={castShadow}
          receiveShadow={receiveShadow}
        />
      ))}
    </group>
  );
}
