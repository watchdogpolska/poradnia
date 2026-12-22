"""
Files of the letters sent through MCP.

A program can put a small file in the call itself, encoded with base64. A model
would have to write that text out, so for it, and for bigger files, there are
short-lived links that any HTTP client can use without the access token.
"""

import base64
import binascii
import os
from datetime import timedelta

from django.core import signing
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.base import ContentFile, File
from django.core.files.temp import NamedTemporaryFile
from django.urls import reverse
from django.utils import timezone
from django.utils.text import get_valid_filename

from poradnia.letters.models import Attachment
from poradnia.mcp.models import PendingUpload

MAX_INLINE_TOTAL = 10 * 1024 * 1024
MAX_UPLOAD_SIZE = 50 * 1024 * 1024
MAX_FILES = 10
LINK_MAX_AGE = 15 * 60
# Time to send the letter after the upload.
UPLOAD_LIFETIME = timedelta(hours=2)
READ_SIZE = 64 * 1024

UPLOAD_SALT = "poradnia.mcp.upload"
DOWNLOAD_SALT = "poradnia.mcp.download"


class FileError(ValueError):
    pass


class FileTooLargeError(FileError):
    pass


class EmptyFileError(FileError):
    pass


def clean_filename(name):
    """The name as the storage and the letter will have it."""
    name = os.path.basename(name.replace("\\", "/")).strip()
    if not name.isprintable():
        raise FileError("The file name is not valid.")
    try:
        return get_valid_filename(name)[-75:]
    except SuspiciousFileOperation:
        raise FileError("The file name is not valid.")


def decode_inline(items):
    files, total = [], 0
    for item in items:
        # Accept a data URI too, as other servers ask for that form.
        content = item["content_base64"]
        if content.startswith("data:"):
            content = content.partition(",")[2]
        try:
            data = base64.b64decode(content, validate=True)
        except (binascii.Error, ValueError):
            raise FileError(f"{item['filename']}: the content is not valid base64.")
        if not data:
            raise FileError(f"{item['filename']}: the file is empty.")
        total += len(data)
        if total > MAX_INLINE_TOTAL:
            raise FileError(
                "Files in one call may have 10 MB in total. Use create_upload_link."
            )
        files.append(ContentFile(data, name=clean_filename(item["filename"])))
    return files


def get_uploads(user, ids):
    """Uploads of this user in the given order; locks them until the commit."""
    uploads = {
        upload.pk: upload
        for upload in PendingUpload.objects.select_for_update().filter(
            user=user, pk__in=ids, created_on__gte=timezone.now() - UPLOAD_LIFETIME
        )
    }
    result = []
    for pk in dict.fromkeys(ids):
        upload = uploads.get(pk)
        if upload is None or not (upload.file or upload.letter_id):
            raise FileError(f"Upload {pk} does not exist, is empty or has expired.")
        result.append(upload)
    return result


def open_uploads(uploads):
    return [File(upload.file.open("rb"), name=upload.filename) for upload in uploads]


def finish_uploads(uploads, letter):
    for upload in uploads:
        # The letter has its own copy. django_cleanup removes this one from disk.
        upload.file.close()
        upload.file = ""
        upload.letter = letter
        upload.save()


def create_upload_url(request, upload):
    token = signing.dumps(upload.pk, salt=UPLOAD_SALT)
    return request.build_absolute_uri(reverse("mcp:upload", args=[token]))


def create_download_url(request, attachment):
    token = signing.dumps([request.user.pk, attachment.pk], salt=DOWNLOAD_SALT)
    return request.build_absolute_uri(reverse("mcp:download", args=[token]))


def find_upload(token):
    pk = signing.loads(token, salt=UPLOAD_SALT, max_age=LINK_MAX_AGE)
    return PendingUpload.objects.select_related("user").get(pk=pk)


def load_download(token):
    return signing.loads(token, salt=DOWNLOAD_SALT, max_age=LINK_MAX_AGE)


def find_attachment(user, pk):
    return Attachment.objects.for_user(user).get(pk=pk)


def store_upload(upload, stream):
    """Copy the request body to the storage without keeping it in memory."""
    size = 0
    with NamedTemporaryFile() as temporary:
        while chunk := stream.read(READ_SIZE):
            size += len(chunk)
            if size > MAX_UPLOAD_SIZE:
                raise FileTooLargeError("The file is larger than 50 MB.")
            temporary.write(chunk)
        if not size:
            raise EmptyFileError("The file is empty.")
        temporary.seek(0)
        upload.file.save(upload.filename, File(temporary))
    return size


def delete_old_uploads():
    limit = timezone.now() - UPLOAD_LIFETIME
    return PendingUpload.objects.filter(created_on__lt=limit).delete()
