from __future__ import annotations

import json
from json.decoder import JSONDecodeError
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction
from django.http.response import Http404, HttpResponseBase, HttpResponseRedirect
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from drf_yasg.utils import swagger_auto_schema
from oauth2_provider.views.base import AuthorizationView
from rest_framework.authtoken.models import Token
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from dandiapi.api.mail import (
    send_approved_user_message,
    send_new_user_message_email,
    send_registered_notice_email,
)
from dandiapi.api.models import UserMetadata
from dandiapi.api.permissions import AuthenticatedRequest, IsApproved

if TYPE_CHECKING:
    from django.http import HttpRequest, HttpResponse


@swagger_auto_schema(
    methods=['GET', 'POST'],
    responses={200: 'The user token'},
)
@api_view(['GET', 'POST'])
@permission_classes([IsApproved])
def auth_token_view(request: AuthenticatedRequest) -> HttpResponseBase:
    if request.method == 'GET':
        token = get_object_or_404(Token, user=request.user)
    elif request.method == 'POST':
        Token.objects.filter(user=request.user).delete()
        token = Token.objects.create(user=request.user)
    return Response(token.key)


# Browsing and downloading public data doesn't need an account. New users who pick this
# answer are told so and can't submit the form, so they never become pending users.
# Questions reach the form as raw JSON in a redirect URL (see `authorize_view`), so keep
# '&', '#' and '+' out of question and choice text.
BROWSE_ONLY_ANSWER = 'Browse or download public data only'

INTENDED_USE_QUESTION = {
    'question': 'What do you want to do on DANDI?',
    'type': 'choice',
    'choices': [
        'Upload or manage data',
        "Access an embargoed Dandiset I'm an owner of",
        'Star Dandisets or contact their owners',
        BROWSE_ONLY_ANSWER,
        'Something else',
    ],
    'no_account_choice': BROWSE_ONLY_ANSWER,
    'max_length': 100,
}

NAME_QUESTIONS = [
    {'question': 'First Name', 'max_length': 100},
    {'question': 'Last Name', 'max_length': 100},
]

QUESTIONS = [
    INTENDED_USE_QUESTION,
    *NAME_QUESTIONS,
    {'question': 'Affiliation(s)', 'max_length': 1000},
    {'question': 'Lab/project website', 'max_length': 1000},
    {
        'question': 'Please describe how your research project will utilize DANDI resources.',
        'max_length': 1000,
    },
]

# questions for new users
NEW_USER_QUESTIONS = QUESTIONS

# questions for existing users who have no first/last name
COLLECT_USER_NAME_QUESTIONS = NAME_QUESTIONS


@require_http_methods(['GET'])
def authorize_view(request: HttpRequest) -> HttpResponse:
    """Override authorization endpoint to handle user questionnaire."""
    if (
        request.user.is_authenticated
        and not request.user.is_superuser
        and request.user.metadata.status == UserMetadata.Status.INCOMPLETE
    ):
        # send user to questionnaire if they haven't filled it out yet
        return HttpResponseRedirect(
            f'{reverse("user-questionnaire")}'
            f'?{request.META["QUERY_STRING"]}&QUESTIONS={json.dumps(NEW_USER_QUESTIONS)}'
        )
    if not request.user.is_anonymous and (
        not request.user.first_name or not request.user.last_name
    ):
        # if this user doesn't have a first/last name available, redirect them to a
        # form to provide those before they can log in.
        return HttpResponseRedirect(
            f'{reverse("user-questionnaire")}'
            f'?{request.META["QUERY_STRING"]}&QUESTIONS={json.dumps(COLLECT_USER_NAME_QUESTIONS)}'
        )

    # otherwise, continue with normal authorization workflow
    return AuthorizationView.as_view()(request)


@swagger_auto_schema()
@api_view(['GET', 'POST'])
@require_http_methods(['GET', 'POST'])
@permission_classes([IsAuthenticated])
@transaction.atomic
def user_questionnaire_form_view(request: AuthenticatedRequest) -> HttpResponse:
    if request.method == 'POST':
        user_metadata: UserMetadata = request.user.metadata
        questionnaire_already_filled_out = user_metadata.questionnaire_form is not None

        # we can't use Django forms here because we're using a JSONField, so we have
        # to extract the request data manually
        req_body = request.POST.dict()

        # The form won't submit this answer, but don't register the user if it arrives anyway.
        if req_body.get(INTENDED_USE_QUESTION['question']) == BROWSE_ONLY_ANSWER:
            return HttpResponseRedirect(settings.DANDI_WEB_APP_URL)

        user_metadata.questionnaire_form = {
            question['question']: req_body.get(question['question'])[: question['max_length']]
            if req_body.get(question['question']) is not None
            else None
            for question in QUESTIONS
        }
        user_metadata.save(update_fields=['questionnaire_form'])

        # Save first and last name if applicable
        if req_body.get('First Name'):
            request.user.first_name = req_body['First Name']
            request.user.save(update_fields=['first_name'])
        if req_body.get('Last Name'):
            request.user.last_name = req_body['Last Name']
            request.user.save(update_fields=['last_name'])

        # Only send emails when the user fills out the questionnaire for the first time.
        # If they go back later and update it for whatever reason, they should not receive
        # another email confirming their registration. Additionally, users who have already
        # been approved that go back and update the form later should also not receive an email.
        if (
            not questionnaire_already_filled_out
            and user_metadata.status == UserMetadata.Status.INCOMPLETE
        ):
            should_auto_approve: bool = any(
                request.user.email.endswith(suffix)
                for suffix in [
                    '.edu',
                    '@alleninstitute.org',
                    '@nih.gov',
                    '@janelia.hhmi.org',
                    '@ccf.org',
                    '.ac.uk',
                    '.mcgill.ca',
                    '@epfl.ch',
                ]
            )

            # auto-approve users with edu emails, otherwise require manual approval
            user_metadata.status = (
                UserMetadata.Status.APPROVED if should_auto_approve else UserMetadata.Status.PENDING
            )
            user_metadata.save(update_fields=['status'])

            # send email indicating the user has signed up
            for socialaccount in request.user.socialaccount_set.all():
                # Send approved email if they have been auto-approved
                if user_metadata.status == UserMetadata.Status.APPROVED:
                    send_approved_user_message(request.user, socialaccount)
                # otherwise, send "awaiting approval" email
                else:
                    send_registered_notice_email(request.user, socialaccount)
                    send_new_user_message_email(request.user, socialaccount)

        # pass on OAuth query string params to auth endpoint
        return HttpResponseRedirect(
            f'{reverse("authorize").rstrip("/")}/?{request.META["QUERY_STRING"]}'
        )

    try:
        # questions to display in the form
        questions = json.loads(request.GET.get('QUESTIONS'))
    except (JSONDecodeError, TypeError) as e:
        raise Http404 from e

    return render(
        request,
        'api/account/questionnaire_form.html',
        {
            'questions': questions,
            'query_params': request.GET.dict(),
            'dandi_web_app_url': settings.DANDI_WEB_APP_URL,
        },
    )
