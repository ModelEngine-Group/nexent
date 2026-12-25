# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
import json
import logging
import mimetypes
import os
import stat
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

from pydantic import Field
from pydantic.fields import FieldInfo
from smolagents.tools import Tool

from nexent.core.agents.sandbox_callbacks import SandboxCallbackPublicError

from ..utils.observer import MessageObserver, ProcessType
from ..utils.tools_common_message import ToolSign, ToolCategory

logger = logging.getLogger("upload_to_s3_tool")


@contextmanager
def _open_upload_file(abs_path: str, workspace: Path):
    """Pin the validated file; never follow a replaced path while uploading."""
    path = Path(abs_path)
    path.relative_to(workspace)
    if os.name == 'nt':
        import ctypes
        import msvcrt
        from ctypes import wintypes

        # Windows lacks openat. Check the opened handle's actual target instead.
        with open(path, 'rb') as stream:
            get_path = ctypes.WinDLL('kernel32', use_last_error=True).GetFinalPathNameByHandleW
            get_path.argtypes = (wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD)
            get_path.restype = wintypes.DWORD
            buffer = ctypes.create_unicode_buffer(32768)
            length = get_path(msvcrt.get_osfhandle(stream.fileno()), buffer, len(buffer), 0)
            if not length or length >= len(buffer):
                raise OSError('Cannot verify the opened upload file')
            def normalized(value):
                if value.startswith('\\\\?\\UNC\\'):
                    return Path('\\\\' + value[8:])
                return Path(value.removeprefix('\\\\?\\'))
            normalized(buffer.value).relative_to(normalized(str(workspace)))
            yield stream
        return

    # Walk the already resolved absolute path, pinning each directory. A leaf
    # O_NOFOLLOW alone would leave replacement of an ancestor exploitable.
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(path.anchor, flags)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    with os.fdopen(fd, 'rb') as stream:
        yield stream


class UploadToS3Tool(Tool):
    """Tool for uploading files from local workspace to S3/MinIO storage."""

    name = "upload_to_s3"
    is_user_selectable = False
    description = (
        "Upload a file from this run's workspace to S3/MinIO. "
        "Returns a permanent S3 URL. Use that URL in user-facing Markdown links "
        "and images; never create or expose a presigned URL in the final answer."
    )
    description_zh = (
        "将本轮工作区文件上传到 S3/MinIO，返回永久 S3 对象地址；最终回答中的文件链接和"
        "图片必须使用该 S3 地址，不要创建或暴露预签名链接。"
    )

    inputs = {
        "file_path": {
            "type": "string",
            "description": (
                "Local file path within the workspace. Use a bare path relative to the "
                "run outputs directory (e.g., 'report.pdf') or an absolute path."
            ),
            "description_zh": (
                "工作区内的本地文件路径，可以使用相对于本次 outputs 目录的裸路径"
                "（如 report.pdf）或绝对路径。"
            ),
        },
        "target_filename": {
            "type": "string",
            "description": (
                "Optional target filename in S3 storage. "
                "If not specified, uses the original local filename."
            ),
            "description_zh": (
                "可选的 S3 目标文件名；未指定时使用原始本地文件名。"
            ),
            "nullable": True,
        },
    }
    output_type = "string"
    category = ToolCategory.FILE.value
    tool_sign = ToolSign.FILE_OPERATION.value

    # Maximum file size for upload (100 MB)
    MAX_UPLOAD_SIZE = 100 * 1024 * 1024

    def __init__(
        self,
        workspace_path: str = Field(description="Local workspace root path", default="/mnt/nexent"),
        minio_client: object = Field(description="MinIO storage client", default=None, exclude=True),
        user_id: str = Field(description="Current user ID for access control", default="", exclude=True),
        tenant_id: str = Field(description="Current tenant ID for access control", default="", exclude=True),
        observer: MessageObserver = Field(description="Message observer", default=None, exclude=True),
        run_id: str = Field(description="Current agent run ID", default="", exclude=True),
        on_upload: object = Field(description="Upload event callback", default=None, exclude=True),
        ensure_local_file: object = Field(description="Sandbox file materializer", default=None, exclude=True),
        uploaded_paths: object = Field(description="Shared uploaded path registry", default=None, exclude=True),
    ):
        super().__init__()
        # Guard against FieldInfo objects when called without arguments
        _default_ws = "/mnt/nexent"
        if not isinstance(workspace_path, str):
            workspace_path = _default_ws
        self.workspace_path = os.path.abspath(workspace_path) if workspace_path else _default_ws
        self.minio_client = minio_client if not isinstance(minio_client, FieldInfo) else None
        self.user_id = user_id if isinstance(user_id, str) else ""
        self.tenant_id = tenant_id if isinstance(tenant_id, str) else ""
        self.observer = observer if hasattr(observer, 'add_message') else None
        self.run_id = run_id if isinstance(run_id, str) else ""
        self.on_upload = on_upload if callable(on_upload) else None
        self.workspace_mapping = None
        self.ensure_local_file = ensure_local_file if callable(ensure_local_file) else None
        self.uploaded_paths: set[str] = uploaded_paths if isinstance(uploaded_paths, set) else set()

    def _validate_path(self, file_path: str) -> str:
        """Validate and resolve file path within the workspace.

        Returns:
            Absolute path within workspace.

        Raises:
            Exception: If path is outside workspace or invalid.
        """
        try:
            if self.workspace_mapping is not None:
                return str(self.workspace_mapping.resolve_file(file_path, self.workspace_path))
            workspace = Path(self.workspace_path).resolve()
            abs_path = (workspace / file_path).resolve()
            abs_path.relative_to(workspace)
        except ValueError as exc:
            raise SandboxCallbackPublicError(
                "Permission denied: file path must be within the workspace directory. "
                "Use a filename from this run's outputs directory. Do not retry a path outside it.",
                status_code=403,
            ) from exc
        return str(abs_path)

    def _build_s3_key(self, filename: str) -> str:
        """Build the S3 object key for the uploaded file.

        Files are stored under: workspace/{user_id}/{run_id}/outputs/{filename}
        """
        target_path = PurePosixPath(str(filename).replace("\\", "/"))
        if target_path.is_absolute() or ".." in target_path.parts:
            raise ValueError("Target filename must stay within the output prefix")
        target_parts = tuple(part for part in target_path.parts if part not in ("", "."))
        if target_parts[:1] == ("outputs",):
            target_parts = target_parts[1:]
        if not target_parts:
            raise ValueError("Target filename cannot be empty")
        safe_name = "/".join(target_parts)
        safe_user = self.user_id.strip()
        safe_run = self.run_id.strip()
        if not safe_user or not safe_run:
            raise ValueError("User and run IDs are required for isolated uploads")
        if any(
            separator in value
            for value in (safe_user, safe_run)
            for separator in ("/", "\\")
        ):
            raise ValueError("User and run IDs must be single path segments")
        return f"workspace/{safe_user}/{safe_run}/outputs/{safe_name}"

    def _upload_path_candidates(self, file_path: str) -> list[str]:
        """Return safe local candidates in generated-output lookup order."""
        if os.path.isabs(file_path):
            return [self._validate_path(file_path)]

        normalized = str(file_path).replace("\\", "/")
        relative_path = PurePosixPath(normalized)
        if relative_path.parts[:1] == ("outputs",):
            # Accept the workspace-root form for compatibility, but never add a
            # second outputs segment.
            return [self._validate_path(normalized)]

        return [
            self._validate_path(str(PurePosixPath("outputs") / relative_path)),
            self._validate_path(normalized),
        ]

    def forward(self, file_path: str, target_filename: str = None) -> str:
        return self._upload(file_path, target_filename, notify=True)

    def upload_artifact(self, file_path: str, target_filename: str) -> dict:
        """Upload a declared artifact without emitting a local-path progress card."""
        return json.loads(self._upload(file_path, target_filename, notify=False, allow_empty=True))

    def _upload(self, file_path: str, target_filename: str | None, *, notify: bool, allow_empty: bool = False) -> str:
        try:
            if notify and self.observer:
                card_content = [{"icon": "upload", "text": "Uploading file"}]
                self.observer.add_message("", ProcessType.CARD, json.dumps(card_content, ensure_ascii=False))

            # 1. Validate inputs
            if not file_path or not file_path.strip():
                raise SandboxCallbackPublicError("File path cannot be empty")

            if self.minio_client is None:
                raise SandboxCallbackPublicError("MinIO client is not configured. Cannot upload files to S3.")

            if not self.user_id:
                raise SandboxCallbackPublicError("User authentication required for uploading files to S3.")
            # 2. Validate local path
            workspace = Path(self.workspace_path).resolve()
            candidates = self._upload_path_candidates(file_path)
            abs_path = next((path for path in candidates if os.path.exists(path)), candidates[0])

            if not os.path.exists(abs_path) and self.ensure_local_file is not None:
                self.ensure_local_file(abs_path)
                abs_path = next(
                    (path for path in candidates if os.path.exists(path)),
                    candidates[0],
                )

            # 3. Check file exists and is a regular file
            if not os.path.exists(abs_path):
                raise SandboxCallbackPublicError(
                    "File does not exist. Verify the output was written before uploading.",
                    status_code=404,
                )

            if not os.path.isfile(abs_path):
                raise SandboxCallbackPublicError("Path is not a regular file.")

            # 4. Validate metadata and upload through the same pinned handle.
            with _open_upload_file(abs_path, workspace) as file_obj:
                info = os.fstat(file_obj.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise SandboxCallbackPublicError("Path is not a regular file.")
                file_size = info.st_size
                if file_size > self.MAX_UPLOAD_SIZE:
                    raise SandboxCallbackPublicError(
                        f"File too large: {file_size} bytes (max {self.MAX_UPLOAD_SIZE} bytes). "
                        f"Please use a smaller file."
                    )
                if file_size == 0 and not allow_empty:
                    raise SandboxCallbackPublicError("File is empty. Write content before uploading.")

                # 5. Determine target filename and S3 key
                target_name = target_filename or os.path.basename(abs_path)
                filename = os.path.basename(target_name)
                try:
                    s3_key = self._build_s3_key(target_name)
                except ValueError as exc:
                    raise SandboxCallbackPublicError(str(exc)) from exc

                # 6. Upload to MinIO without reopening the mutable path.
                success, result = self.minio_client.upload_fileobj(file_obj, s3_key)
                if not success:
                    raise SandboxCallbackPublicError(
                        "S3 storage rejected the upload. Check the bucket configuration and write access.",
                        internal_message=f"Failed to upload file to S3: {result}",
                        status_code=502,
                    )

            # 7. Build the permanent S3 reference. Browser-facing URLs are
            # derived by the frontend and authenticated file API at render time.
            bucket = self.minio_client.default_bucket or "default"
            s3_url = f"s3://{bucket}/{s3_key}"

            logger.info(f"Successfully uploaded {abs_path} -> {s3_url} ({file_size} bytes)")

            # 8. Return result
            relative_path = os.path.relpath(abs_path, self.workspace_path)
            response = {
                "status": "success",
                "local_path": relative_path,
                "s3_url": s3_url,
                "filename": filename,
                "object_name": s3_key,
                "name": filename,
                "type": "file",
                "size": file_size,
                "url": s3_url,
                "mime_type": mimetypes.guess_type(filename)[0] or "application/octet-stream",
                "file_size_bytes": file_size,
                "message": f"File uploaded successfully to {s3_url}",
            }
            self.uploaded_paths.add(os.path.normcase(os.path.abspath(abs_path)))
            if notify and self.on_upload is not None:
                self.on_upload(dict(response))
            return json.dumps(response, ensure_ascii=False)

        except SandboxCallbackPublicError as exc:
            log = logger.warning if exc.status_code < 500 else logger.error
            log("Upload rejected run_id=%s status=%s: %s", self.run_id, exc.status_code, exc.public_message)
            raise SandboxCallbackPublicError(
                f"Failed to upload file: {exc.public_message}",
                internal_message=f"Failed to upload file: {exc}",
                status_code=exc.status_code,
            ) from exc
        except Exception as exc:
            logger.exception("Upload failed run_id=%s", self.run_id)
            raise SandboxCallbackPublicError("Failed to upload file. Please try again.") from exc
