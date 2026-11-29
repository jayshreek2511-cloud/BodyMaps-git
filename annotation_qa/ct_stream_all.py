"""Resumable PanTSMini CT archive stream.

Archive names/layout are documented in CT_DATA_SOURCE_FINDINGS.md and match
blind_stream_png.py: tar members are PanTS_########/ct.nii.gz. Archives are read
over HTTPS in tarfile r|gz mode, never saved to disk. A cancelled gzip stream
cannot resume at a compressed byte offset; rerun replays that shard and
hash-verifies/skips already completed cases.

A case completes only after the member is fully written, SHA-256 recorded, its
entire .nii.gz payload decompresses, and its grid matches stomach and colon
references after lossless RAS axis permutation/flip only. No resampling.
"""
from __future__ import annotations
import argparse, csv, gzip, hashlib, json, os, re, shutil, sys, tarfile, time
import urllib.error, urllib.parse, urllib.request, uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterator, Mapping, Sequence
import nibabel as nib
import numpy as np

REPO_ID = "BodyMaps/PanTSMini"
DEFAULT_REVISION = "main"
DEFAULT_INVENTORY = Path(r"D:\PanTS_data\full_pantsmini_inventory_verified\dataset_inventory.csv")
DEFAULT_LABELS = Path(r"D:\PanTS_data\labels")
DEFAULT_DEST = Path(r"D:\PanTS_data\ct_all")
BLIND_KEY = Path(r"D:\PanTS_data\blind_block1001_2000\sample_KEY.csv")
EXPECTED_CASES = 9901
ATOL = 1e-4
CHUNK = 1024 * 1024
STATUS_CSV = "ct_stream_all.csv"
SUMMARY_TXT = "ct_stream_summary.txt"
SOURCE_JSON = "ct_stream_source.json"
FIELDS = ("case_id","archive","archive_revision","archive_member","status","ct_path",
          "bytes","sha256","geometry_status","shape","spacing_mm","candidate_path",
          "attempts","updated_utc","archive_member_found","message")
DONE = {"downloaded_valid","reused_verified","skipped_valid"}
CASE_RE = re.compile(r"^PanTS_(\d{8})$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")

@dataclass(frozen=True)
class Shard:
    name: str
    first: int
    last: int
    def contains(self, number: int) -> bool:
        return self.first <= number <= self.last

SHARDS = (
    Shard("PanTSMini_ImageTr_00000001_00001000.tar.gz",1,1000),
    Shard("PanTSMini_ImageTr_00001001_00002000.tar.gz",1001,2000),
    Shard("PanTSMini_ImageTr_00002001_00003000.tar.gz",2001,3000),
    Shard("PanTSMini_ImageTr_00003001_00004000.tar.gz",3001,4000),
    Shard("PanTSMini_ImageTr_00004001_00005000.tar.gz",4001,5000),
    Shard("PanTSMini_ImageTr_00005001_00006000.tar.gz",5001,6000),
    Shard("PanTSMini_ImageTr_00006001_00007000.tar.gz",6001,7000),
    Shard("PanTSMini_ImageTr_00007001_00008000.tar.gz",7001,8000),
    Shard("PanTSMini_ImageTr_00008001_00009000.tar.gz",8001,9000),
    Shard("PanTSMini_ImageTe_00009001_00009901.tar.gz",9001,9901),
)

def case_num(case_id: str) -> int:
    m = CASE_RE.fullmatch(str(case_id))
    if not m:
        raise ValueError(f"Invalid case ID: {case_id!r}")
    return int(m.group(1))

def shard_for_case(case_id: str) -> Shard:
    n = case_num(case_id)
    for shard in SHARDS:
        if shard.contains(n):
            return shard
    raise ValueError(f"No documented shard for {case_id}")

def archive_url(shard: Shard, revision: str) -> str:
    name = urllib.parse.quote(shard.name, safe="")
    rev = urllib.parse.quote(revision, safe="")
    return f"https://huggingface.co/datasets/{REPO_ID}/resolve/{rev}/{name}"

def member_case_id(name: str) -> str | None:
    parts = name.replace("\\","/").lstrip("/").removeprefix("./").split("/")
    if len(parts) == 2 and parts[1] == "ct.nii.gz" and CASE_RE.fullmatch(parts[0]):
        return parts[0]
    return None

def _truth(v) -> bool:
    return str(v).strip().lower() in {"true","1","yes"}

def load_inventory(path: Path, labels_root: Path, expected_count: int = EXPECTED_CASES) -> dict[str,dict]:
    rows = {}
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        reader = csv.DictReader(f)
        need = {"case_id","stomach_annotation_available","colon_annotation_available"}
        if need-set(reader.fieldnames or ()):
            raise ValueError(f"inventory is missing columns: {sorted(need-set(reader.fieldnames or ()))}")
        for row in reader:
            cid = str(row.get("case_id","")).strip()
            case_num(cid)
            if cid in rows:
                raise ValueError(f"duplicate inventory case: {cid}")
            refs = {}
            for organ in ("stomach","colon"):
                expected = Path(labels_root)/cid/"segmentations"/f"{organ}.nii.gz"
                if not _truth(row.get(f"{organ}_annotation_available","")) or not expected.is_file():
                    raise FileNotFoundError(f"{cid} missing verified {organ} label: {expected}")
                recorded = str(row.get(f"{organ}_path","")).strip()
                if recorded and Path(recorded).resolve()!=expected.resolve():
                    raise ValueError(f"inventory {organ} path disagrees with case ID {cid}")
                refs[organ] = expected
            rows[cid] = {"refs":refs,"raw":row}
    if len(rows)!=expected_count:
        raise ValueError(f"expected {expected_count} inventory cases; found {len(rows)}")
    missing=[f"PanTS_{n:08d}" for n in range(1,expected_count+1) if f"PanTS_{n:08d}" not in rows]
    if missing:
        raise ValueError(f"inventory is not complete 1..{expected_count}; missing {missing[:10]}")
    for cid in rows:
        shard_for_case(cid)
    return rows

def load_candidate_case_ids(path: Path, inventory: Mapping[str,dict]) -> tuple[set[str],int]:
    """Return unique cases for eligible stomach/colon candidate rows only."""
    pairs=set();case_ids=set()
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        required={"case_id","organ"}
        if required-set(reader.fieldnames or ()):
            raise ValueError("candidate CSV must contain case_id and organ columns")
        for row in reader:
            cid=str(row.get("case_id","")).strip()
            organ=str(row.get("organ","")).strip().lower()
            if not cid:
                raise ValueError("candidate CSV contains a blank case_id")
            case_num(cid)
            if organ not in {"stomach","colon"}:
                raise ValueError(f"invalid candidate organ for {cid}: {organ or '<blank>'}")
            pair=(cid,organ)
            if pair in pairs:
                raise ValueError(f"duplicate candidate case-organ pair: {pair}")
            pairs.add(pair)
            if str(row.get("status_v2","")).strip().lower() in {"provisional_ok","not_assessable"}:
                continue
            if cid not in inventory:
                raise ValueError(f"candidate case is absent from verified inventory: {cid}")
            case_ids.add(cid)
    if not case_ids:
        raise ValueError("candidate CSV contains no eligible cases to stream")
    return case_ids,len(pairs)

def load_blind_key(path: Path = BLIND_KEY) -> dict[str,str]:
    """Use only blind_id/case_id values; group and review fields are ignored."""
    result={}
    with Path(path).open(encoding="utf-8-sig",newline="") as f:
        reader=csv.DictReader(f)
        if not {"blind_id","case_id"}.issubset(reader.fieldnames or ()):
            raise ValueError("blind key must contain blind_id and case_id")
        for row in reader:
            bid,cid=str(row["blind_id"]).strip(),str(row["case_id"]).strip()
            case_num(cid)
            if bid in result and result[bid]!=cid:
                raise ValueError(f"ambiguous blind key {bid}")
            result[bid]=cid
    return result

def case_id_from_local_path(path: Path, blind_map: Mapping[str,str]) -> str | None:
    parent=Path(path).parent.name
    if CASE_RE.fullmatch(parent): return parent
    if parent.isdigit(): return f"PanTS_{int(parent):08d}"
    return blind_map.get(parent)

def local_candidates(rows: Mapping[str,dict], key_path: Path,
                    path_errors: list[str] | None = None) -> dict[str,Path]:
    blind=load_blind_key(key_path)
    found={}
    for cid,row in rows.items():
        raw=str(row["raw"].get("ct_path","")).strip()
        if not raw: continue
        p=Path(raw)
        if p.is_file():
            if case_id_from_local_path(p,blind)!=cid:
                message=f"local CT path does not map to {cid}: {p}"
                if path_errors is None: raise ValueError(message)
                path_errors.append(message)
                continue
            found[cid]=p
    return found

def _ras(img):
    r=nib.as_closest_canonical(img)
    return tuple(map(int,r.shape[:3])),np.asarray(r.affine,dtype=float),tuple(map(float,r.header.get_zooms()[:3]))

def ras_grids_match(a: Path,b: Path,atol: float=ATOL) -> bool:
    ia,ib=nib.load(str(a),mmap=True),nib.load(str(b),mmap=True)
    sa,aa,_=_ras(ia); sb,ab,_=_ras(ib)
    return sa==sb and np.allclose(aa,ab,rtol=0,atol=atol)

def validate_nifti(path: Path) -> dict:
    """Validate 3D header and fully decompress gzip in bounded memory (CRC check)."""
    p=Path(path)
    if not p.is_file() or p.stat().st_size<=0 or not p.name.lower().endswith(".nii.gz"):
        raise ValueError("missing, empty, or not .nii.gz")
    img=nib.load(str(p),mmap=True)
    shape=tuple(map(int,img.shape))
    if len(shape)!=3 or any(n<=0 for n in shape): raise ValueError(f"expected 3D NIfTI, got {shape}")
    aff=np.asarray(img.affine,dtype=float); zoom=tuple(map(float,img.header.get_zooms()[:3]))
    if aff.shape!=(4,4) or not np.isfinite(aff).all(): raise ValueError("invalid NIfTI affine")
    if len(zoom)!=3 or not np.isfinite(zoom).all() or any(n<=0 for n in zoom): raise ValueError("invalid spacing")
    need=int(img.header.get_data_offset())+int(np.prod(shape))*int(img.get_data_dtype().itemsize)
    unpacked=0
    with gzip.open(p,"rb") as f:
        for block in iter(lambda:f.read(CHUNK),b""): unpacked+=len(block)
    if unpacked<need: raise ValueError(f"truncated payload {unpacked} < {need}")
    rs,ra,rz=_ras(img)
    return {"shape":shape,"spacing":zoom,"axcodes":"".join(map(str,nib.aff2axcodes(aff))),
            "ras_shape":rs,"ras_spacing":rz,"ras_affine":ra,"bytes":p.stat().st_size}

def validate_ct_grid(ct: Path,refs: Mapping[str,Path]) -> dict:
    info=validate_nifti(ct)
    for organ in ("stomach","colon"):
        validate_nifti(refs[organ])
        if not ras_grids_match(ct,refs[organ]):
            raise ValueError(f"separate_geometry_mismatch_{organ}")
    info["geometry_status"]="ras_grid_matches_stomach_and_colon"
    return info

def sha256_file(path: Path) -> str:
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(CHUNK),b""): h.update(block)
    return h.hexdigest()

def safe_error(exc: BaseException) -> str:
    if isinstance(exc,urllib.error.HTTPError): return f"HTTPError {exc.code}: {exc.reason}"
    if isinstance(exc,urllib.error.URLError): return f"URLError: {exc.reason}"
    msg=re.sub(r"https?://\S+","<url>",str(exc))
    return f"{type(exc).__name__}: {msg[:400]}"

def resolve_revision(revision: str,timeout: int) -> str:
    """Small public metadata request only; no archive payload is fetched."""
    if SHA_RE.fullmatch(revision): return revision.lower()
    url=f"https://huggingface.co/api/datasets/{REPO_ID}/revision/{urllib.parse.quote(revision,safe='')}"
    req=urllib.request.Request(url,headers={"User-Agent":"PanTSMini-CT-stream/1.0"})
    with urllib.request.urlopen(req,timeout=timeout) as response:
        info=json.loads(response.read().decode("utf-8"))
    sha=str(info.get("sha","")).lower()
    if not SHA_RE.fullmatch(sha): raise ValueError("dataset metadata returned no valid commit SHA")
    return sha

def freeze_revision(dest: Path,requested: str,timeout: int) -> str:
    p=Path(dest)/SOURCE_JSON
    if p.exists():
        data=json.loads(p.read_text(encoding="utf-8"))
        if data.get("repo_id")!=REPO_ID or data.get("archives")!=[s.name for s in SHARDS]:
            raise ValueError("existing source manifest does not match documented source")
        sha=str(data.get("revision","")).lower()
        if not SHA_RE.fullmatch(sha): raise ValueError("invalid source revision pin")
        if requested!=DEFAULT_REVISION and requested.lower()!=sha: raise ValueError("requested revision differs from frozen pin")
        return sha
    sha=resolve_revision(requested,timeout)
    data={"repo_id":REPO_ID,"revision":sha,"requested_revision":requested,
          "archives":[s.name for s in SHARDS],"member_layout":"<case_id>/ct.nii.gz"}
    with p.open("x",encoding="utf-8",newline="\n") as f:
        json.dump(data,f,indent=2); f.write("\n")
    return sha

class CountingReader:
    def __init__(self,source): self.source=source; self.bytes_read=0
    def read(self,size=-1):
        b=self.source.read(size); self.bytes_read+=len(b); return b
    def readable(self): return True
    def seekable(self): return False
    def close(self): self.source.close()

def iter_tar_files(source) -> Iterator[tuple[tarfile.TarInfo,BinaryIO]]:
    with tarfile.open(fileobj=source,mode="r|gz") as tar:
        for member in tar:
            if member.isfile():
                f=tar.extractfile(member)
                if f is not None: yield member,f

def _temp_path(target: Path) -> Path:
    return target.parent/f".ct.part.{os.getpid()}.{uuid.uuid4().hex}.nii.gz"

def publish_exclusive(staged: Path,target: Path) -> None:
    if target.exists(): raise FileExistsError(f"refusing to overwrite {target}")
    target.parent.mkdir(parents=True,exist_ok=True)
    os.rename(staged,target)

def _copy_member(src: BinaryIO,staged: Path|None) -> tuple[int,str]:
    h=hashlib.sha256(); total=0
    out=staged.open("xb") if staged is not None else None
    try:
        while True:
            b=src.read(CHUNK)
            if not b: break
            h.update(b); total+=len(b)
            if out is not None: out.write(b)
        if out is not None: out.flush(); os.fsync(out.fileno())
    finally:
        if out is not None: out.close()
    return total,h.hexdigest()

def _time() -> str: return datetime.now(timezone.utc).isoformat(timespec="seconds")

class Status:
    def __init__(self,path:Path,inventory:Mapping[str,dict],dest:Path,revision:str):
        self.path,self.dest,self.revision=Path(path),Path(dest),revision
        self.rows={}
        if self.path.exists():
            with self.path.open(encoding="utf-8-sig",newline="") as f:
                reader=csv.DictReader(f)
                if set(FIELDS)-set(reader.fieldnames or ()): raise ValueError("incompatible status CSV schema")
                for row in reader:
                    cid=row.get("case_id","")
                    if cid not in inventory or cid in self.rows: raise ValueError(f"unknown/duplicate status ID {cid}")
                    self.rows[cid]=row
        for cid in inventory: self.rows.setdefault(cid,{k:(cid if k=="case_id" else "") for k in FIELDS})
        for cid,row in self.rows.items():
            if row.get("status") not in DONE: continue
            try:
                if row.get("archive_revision")!=revision: raise ValueError("source revision changed")
                target=self.target(cid); info=validate_ct_grid(target,inventory[cid]["refs"])
                if sha256_file(target)!=row.get("sha256") or target.stat().st_size!=int(row.get("bytes") or 0):
                    raise ValueError("stored size/checksum changed")
                row.update(shape="x".join(map(str,info["shape"])),spacing_mm=";".join(map(str,info["spacing"])),
                           geometry_status=info["geometry_status"])
            except Exception as exc: row.update(status="pending",message=f"revalidate with archive: {safe_error(exc)}")
    def target(self,cid): return self.dest/cid/"ct.nii.gz"
    def complete(self,cid): return self.rows[cid].get("status") in DONE
    def update(self,cid,**kwargs): self.rows[cid].update(kwargs); self.rows[cid]["updated_utc"]=_time()
    def flush(self):
        tmp=self.path.with_name(self.path.name+f".tmp.{os.getpid()}.{uuid.uuid4().hex}")
        with tmp.open("x",encoding="utf-8",newline="") as f:
            w=csv.DictWriter(f,fieldnames=FIELDS,extrasaction="ignore");w.writeheader()
            for cid in sorted(self.rows,key=case_num):w.writerow(self.rows[cid])
            f.flush();os.fsync(f.fileno())
        os.replace(tmp,self.path)

def _fail(store,cid,shard,msg,attempt,status):
    store.update(cid,archive=shard.name,archive_revision=store.revision,
                 archive_member=f"{cid}/ct.nii.gz",status=status,ct_path=str(store.target(cid)),
                 attempts=str(attempt),message=msg)

def _handle(cid,member,extracted,shard,inventory,store,candidates,attempt):
    target=store.target(cid)
    target.parent.mkdir(parents=True,exist_ok=True)
    staged=None if target.exists() else _temp_path(target)
    try:
        size,digest=_copy_member(extracted,staged)
        if size!=member.size: raise ValueError(f"member length {size} != header {member.size}")
        if target.exists():
            info=validate_ct_grid(target,inventory[cid]["refs"])
            if target.stat().st_size!=size or sha256_file(target)!=digest:
                _fail(store,cid,shard,"existing destination differs from archive; left untouched",attempt,"failed_existing_conflict")
                return
            store.update(cid,archive=shard.name,archive_revision=store.revision,archive_member=member.name,
                         status="skipped_valid",ct_path=str(target),bytes=str(size),sha256=digest,
                         geometry_status=info["geometry_status"],shape="x".join(map(str,info["shape"])),
                         spacing_mm=";".join(map(str,info["spacing"])),attempts=str(attempt),
                         message="existing file matched archive SHA-256")
            return
        info=validate_ct_grid(staged,inventory[cid]["refs"])
        candidate=candidates.get(cid); status="downloaded_valid"; candidate_path=""
        if candidate and candidate[1]==digest and candidate[0].stat().st_size==size:
            staged.unlink(); staged=_temp_path(target); shutil.copyfile(candidate[0],staged)
            if sha256_file(staged)!=digest: raise ValueError("local candidate changed during copy")
            info=validate_ct_grid(staged,inventory[cid]["refs"])
            status,candidate_path="reused_verified",str(candidate[0])
        elif candidate: candidate_path=str(candidate[0])
        publish_exclusive(staged,target);staged=None
        store.update(cid,archive=shard.name,archive_revision=store.revision,archive_member=member.name,
                     status=status,ct_path=str(target),bytes=str(size),sha256=digest,
                     geometry_status=info["geometry_status"],shape="x".join(map(str,info["shape"])),
                     spacing_mm=";".join(map(str,info["spacing"])),candidate_path=candidate_path,
                     attempts=str(attempt),message="local CT matched archive byte-for-byte" if status=="reused_verified"
                     else "streamed member fully validated")
    except KeyboardInterrupt:
        if staged is not None:
            try:staged.unlink(missing_ok=True)
            except OSError:pass
        raise
    except Exception as exc:
        if staged is not None:
            try:staged.unlink(missing_ok=True)
            except OSError:pass
        status="failed_geometry_mismatch" if "separate_geometry_mismatch" in str(exc) else "failed_corrupt_archive_member"
        _fail(store,cid,shard,safe_error(exc),attempt,status)

def _shard_cases(shard,inventory):
    return {cid for cid in inventory if shard.contains(case_num(cid))}

def _open(shard,revision,timeout):
    req=urllib.request.Request(archive_url(shard,revision),
        headers={"User-Agent":"PanTSMini-CT-stream/1.0","Accept-Encoding":"identity"})
    return urllib.request.urlopen(req,timeout=timeout)

def stream_shard(shard,inventory,store,candidates,timeout,retries,errors,byte_total,checkpoint):
    wanted=_shard_cases(shard,inventory)
    if all(store.complete(cid) for cid in wanted):
        print(f"SKIP {shard.name}: all {len(wanted)} cases validated",flush=True);return
    print(f"STREAM {shard.name}: {len(wanted)} cases",flush=True)
    for attempt in range(1,retries+1):
        seen=set();response=counter=None
        try:
            response=_open(shard,store.revision,timeout);counter=CountingReader(response); n=0
            for member,extracted in iter_tar_files(counter):
                cid=member_case_id(member.name)
                if cid not in wanted:
                    extracted.close();continue
                if cid in seen:
                    extracted.close();_fail(store,cid,shard,"duplicate member in archive",attempt,"failed_duplicate_member");continue
                seen.add(cid);store.update(cid,archive_member_found="true");_handle(cid,member,extracted,shard,inventory,store,candidates,attempt);extracted.close();n+=1
                if n%checkpoint==0:
                    store.flush();byte_total[0]+=counter.bytes_read;counter.bytes_read=0
                    print(f"  {len(seen)}/{len(wanted)} members; {sum(store.complete(x) for x in wanted)} validated",flush=True)
            missing=wanted-seen
            for cid in missing:
                if not store.complete(cid):_fail(store,cid,shard,"member missing at archive EOF",attempt,"failed_missing_member")
            if missing:errors.append(f"{shard.name}: {len(missing)} expected members missing")
            byte_total[0]+=counter.bytes_read;store.flush()
            print(f"DONE {shard.name}: found {len(seen)}/{len(wanted)} members",flush=True);return
        except KeyboardInterrupt:
            if counter:byte_total[0]+=counter.bytes_read
            raise
        except Exception as exc:
            if counter:byte_total[0]+=counter.bytes_read
            msg=safe_error(exc);errors.append(f"{shard.name}, attempt {attempt}/{retries}: {msg}");store.flush()
            if attempt<retries:
                delay=min(30,2**attempt);print(f"  retrying shard from start after {delay}s: {msg}",flush=True);time.sleep(delay)
            else:
                for cid in wanted:
                    if not store.complete(cid):_fail(store,cid,shard,f"stream failed after {retries} attempts: {msg}",attempt,"failed_download")
                store.flush()
        finally:
            if response:
                try:response.close()
                except Exception:pass

def _counts(store):
    out={}
    for row in store.rows.values():
        s=row.get("status") or "pending";out[s]=out.get(s,0)+1
    return out

def summary(store,byte_count,errors,elapsed):
    c=_counts(store);done=sum(c.get(x,0) for x in DONE);failed=sum(v for k,v in c.items() if k.startswith("failed"))
    lines=["PanTSMini CT archive stream progress",f"Updated UTC: {_time()}",
           f"Repository: {REPO_ID}; frozen revision: {store.revision}",f"Destination: {store.dest}",
           f"Total inventory cases: {len(store.rows)}",f"Archive case members found: {sum(1 for r in store.rows.values() if r.get('archive_member_found')=='true')}",f"Completed: {done}",
           f"Downloaded: {c.get('downloaded_valid',0)}",f"Reused verified local CTs: {c.get('reused_verified',0)}",
           f"Skipped after archive SHA-256 check: {c.get('skipped_valid',0)}",
           f"Failed: {failed}",f"Remaining: {len(store.rows)-done}",
           f"Status counts: {json.dumps(c,sort_keys=True)}",
           f"Network bytes read (including retries): {byte_count} ({byte_count/1e9:.3f} GB)",
           f"Elapsed this run: {elapsed:.1f}s ({elapsed/60:.2f} min)",f"Archive errors: {len(errors)}"]
    lines += [f"- {e}" for e in errors[-25:]]
    return "\n".join(lines)+"\n"

def write_summary(dest,text):
    p=Path(dest)/SUMMARY_TXT;tmp=p.with_name(p.name+f".tmp.{os.getpid()}.{uuid.uuid4().hex}")
    with tmp.open("x",encoding="utf-8",newline="\n") as f:f.write(text);f.flush();os.fsync(f.fileno())
    os.replace(tmp,p)

def preflight(inventory,dest,labels_root):
    d=Path(dest).resolve();l=Path(labels_root).resolve()
    if d==l or d in l.parents or l in d.parents:raise ValueError("CT destination must be separate from labels")
    print(f"Preflight: {len(inventory)} unique cases with both reference files")
    for shard in SHARDS:print(f"  {shard.name}: {len(_shard_cases(shard,inventory))} case IDs")
    print(f"Destination: {dest}")

def run(args):
    all_inventory=load_inventory(args.inventory,args.labels_root)
    if args.cases_file:
        candidate_ids,candidate_pair_count=load_candidate_case_ids(args.cases_file,all_inventory)
        inv={cid:all_inventory[cid] for cid in sorted(candidate_ids,key=case_num)}
        print(f"Candidate-only stream: {candidate_pair_count} organ rows across {len(inv)} unique cases",flush=True)
    else:
        inv=all_inventory
    preflight(inv,args.dest,args.labels_root)
    if args.preflight_only:
        print("No network call or stream opened.");return 0
    args.dest.mkdir(parents=True,exist_ok=True)
    revision=freeze_revision(args.dest,args.revision,args.timeout)
    store=Status(args.dest/STATUS_CSV,inv,args.dest,revision);store.flush()
    candidate_errors=[]
    paths=local_candidates(inv,args.blind_key,candidate_errors);candidates={}
    for n,(cid,p) in enumerate(paths.items(),1):
        try:validate_ct_grid(p,inv[cid]["refs"]);candidates[cid]=(p,sha256_file(p))
        except Exception as exc:candidate_errors.append(f"{cid}: {safe_error(exc)}")
        if n%10==0 or n==len(paths):
            print(f"Local CT validation: {n}/{len(paths)} candidates checked; {len(candidates)} reusable",flush=True)
    print(f"Local candidate CTs: {len(paths)}; readable and grid-valid: {len(candidates)}",flush=True)
    errors=[f"local candidate not reusable: {x}" for x in candidate_errors]
    byte_count=[0];start=time.monotonic()
    try:
        for shard in SHARDS:
            stream_shard(shard,inv,store,candidates,args.timeout,args.retries,errors,byte_count,args.checkpoint)
            store.flush();write_summary(args.dest,summary(store,byte_count[0],errors,time.monotonic()-start))
    except KeyboardInterrupt:
        store.flush();write_summary(args.dest,summary(store,byte_count[0],errors,time.monotonic()-start))
        print("Interrupted safely; rerun the same command to resume.");return 130
    report=summary(store,byte_count[0],errors,time.monotonic()-start)
    store.flush();write_summary(args.dest,report);print(report)
    return 0 if all(store.complete(cid) for cid in inv) else 2

def build_parser():
    p=argparse.ArgumentParser(description="Stream and validate all PanTSMini CTs without saving tar archives.")
    p.add_argument("--inventory",type=Path,default=DEFAULT_INVENTORY)
    p.add_argument("--labels-root",type=Path,default=DEFAULT_LABELS)
    p.add_argument("--dest",type=Path,default=DEFAULT_DEST)
    p.add_argument("--revision",default=DEFAULT_REVISION)
    p.add_argument("--blind-key",type=Path,default=BLIND_KEY)
    p.add_argument("--cases-file",type=Path,help="optional case_id/organ CSV; stream only its unique eligible cases")
    p.add_argument("--timeout",type=int,default=120)
    p.add_argument("--retries",type=int,default=3)
    p.add_argument("--checkpoint",type=int,default=50)
    p.add_argument("--preflight-only",action="store_true")
    return p

def main(argv:Sequence[str]|None=None):
    parser=build_parser();args=parser.parse_args(argv)
    if min(args.timeout,args.retries,args.checkpoint)<=0:parser.error("timeout, retries and checkpoint must be positive")
    try:return run(args)
    except KeyboardInterrupt:
        print("Interrupted before archive processing; no case marked complete.");return 130
    except Exception as exc:
        print(f"Setup/stream error: {safe_error(exc)}",file=sys.stderr);return 2

if __name__=="__main__":
    raise SystemExit(main())
