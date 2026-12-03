// SPDX-FileCopyrightText: 2026 Hawk Fugagli
// SPDX-License-Identifier: AGPL-3.0-or-later
package com.tracks.app.run

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import java.util.Locale

/**
 * Telling the runner things without them having to look.
 *
 * A phone in an armband, in a pocket, or in a hand at the bottom of a swinging
 * arm is a phone nobody is reading. Every number this app computes during a run
 * is worthless unless it can arrive some other way, so each kilometre is spoken
 * and buzzed.
 *
 * ## Both, not either
 *
 * The buzz is not a fallback for the speech, it is the half that works. Speech
 * loses to wind, to traffic, and to anyone running with music in; a vibration
 * against the body is felt through all three. What the buzz cannot carry is the
 * split time, which is what the speech is for. Together they say "a kilometre
 * has happened" reliably and "it took four minutes ten" when conditions allow.
 *
 * ## Failing quietly is correct here
 *
 * A device with no TTS engine installed, or no voice for the locale, or no
 * vibrator, is a device where the run still records perfectly. Every call here
 * is best-effort by design — the alternative is a run that refuses to start
 * because the phone cannot talk.
 */
class RunCues(
    context: Context,
    /**
     * Take audio focus for each line, briefly and letting music duck: for
     * turn-by-turn directions. A car's head unit plays navigation prompts
     * only from an app that holds focus this way, and Google's review asks
     * for exactly this request (docs/android-auto-plan.md). Off for a run's
     * cues, which keep their old behaviour on the phone.
     */
    private val guidanceFocus: Boolean = false,
) {

    private val attributes = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()

    private val audio = context.getSystemService(AudioManager::class.java)
    private val focusRequest = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
        .setAudioAttributes(attributes)
        .build()

    /** Lines queued with the engine and not yet finished; focus is held while any are. */
    private var speaking = 0
    private var nextId = 0

    private var tts: TextToSpeech? = null
    private var ready = false

    /**
     * Said before the engine was ready. The engine takes a moment to start, and
     * the first cues -- "Starting run" above all -- come straight after this is
     * built, so they were silently dropped; now they wait and go out in order.
     */
    private val pending = mutableListOf<String>()

    private val vibrator: Vibrator? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
        (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager)?.defaultVibrator
    } else {
        @Suppress("DEPRECATION")
        context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
    }

    init {
        runCatching {
            tts = TextToSpeech(context.applicationContext) { status ->
                ready = status == TextToSpeech.SUCCESS
                if (ready) {
                    // Whatever the phone is set to. A split time read out in the
                    // wrong language is worse than one not read out at all.
                    runCatching { tts?.language = Locale.getDefault() }
                    // Spoken as guidance, which plays at media volume and dips
                    // any music under it, rather than at the default stream.
                    runCatching { tts?.setAudioAttributes(attributes) }
                    if (guidanceFocus) runCatching { tts?.setOnUtteranceProgressListener(focusReleaser) }
                    val waiting = synchronized(pending) { pending.toList().also { pending.clear() } }
                    waiting.forEach(::say)
                } else {
                    android.util.Log.w("TracksCues", "speech engine did not start (status $status); cues are silent")
                    synchronized(pending) { pending.clear() }
                }
            }
        }
    }

    /** [text] is the whole opening line: "Starting run. Walk for 5 minutes." */
    fun announceStart(text: String) {
        buzz(START_MS)
        say(text)
    }

    /** Cuts in over whatever was still being said: a pause is news now. */
    fun announcePause() {
        interrupt()
        buzz(SHORT_MS)
        say("Paused.")
    }

    fun announceResume() {
        interrupt()
        buzz(SHORT_MS)
        say("Resumed.")
    }

    /**
     * Stop talking and drop everything queued. For a skip: spamming Skip
     * used to read out every step passed over, one after another, long after
     * the screen had moved on. The caller then says only what the step it
     * landed on needs.
     */
    fun interrupt() {
        synchronized(pending) { pending.clear() }
        runCatching { tts?.stop() }
        // stop() reports no utterance as done, so the focus is given back here.
        releaseFocus(all = true)
    }

    /** [text] is the split's line, from [SpokenCues.split]. */
    fun announceSplit(text: String) {
        buzz(SPLIT_MS)
        say(text)
    }

    /**
     * The next step of a guided workout.
     *
     * Spoken and buzzed like a split, because it is the same problem: the phone
     * is in a pocket and the interval has just changed. The buzz alone says
     * "something changed, look if you can"; the speech says what to do, for
     * whoever can hear it.
     */
    fun announceStep(text: String) {
        buzz(SPLIT_MS)
        say(text)
    }

    /** A buzz with nothing said — a rest that has ended, for a lifter across the room. */
    fun nudge() = buzz(SPLIT_MS)

    /** Just the words — for a caller that has already buzzed or means not to. */
    fun speak(text: String) = say(text)

    /** [text] is the closing line, from [SpokenCues.finish]. */
    fun announceFinish(text: String) {
        buzz(FINISH_MS)
        say(text)
    }

    fun release() {
        runCatching {
            tts?.stop()
            tts?.shutdown()
        }
        releaseFocus(all = true)
        tts = null
        ready = false
    }

    private fun say(text: String) {
        if (tts == null) return
        if (!ready) {
            synchronized(pending) { pending += text }
            return
        }
        // QUEUE_ADD, not FLUSH: two cues can land within a second of each other
        // at the end of a run, and flushing would drop the first one.
        if (guidanceFocus) {
            synchronized(this) {
                if (speaking == 0) runCatching { audio?.requestAudioFocus(focusRequest) }
                speaking++
            }
        }
        val queued = runCatching { tts?.speak(text, TextToSpeech.QUEUE_ADD, null, "cue-${nextId++}") }.getOrNull()
        if (queued != TextToSpeech.SUCCESS) releaseFocus(all = false)
    }

    /** One line finished (or [all] of them stopped): give focus back once none is left. */
    private fun releaseFocus(all: Boolean) {
        if (!guidanceFocus) return
        synchronized(this) {
            if (speaking == 0) return
            speaking = if (all) 0 else speaking - 1
            if (speaking == 0) runCatching { audio?.abandonAudioFocusRequest(focusRequest) }
        }
    }

    // The engine calls back on its own thread; releaseFocus is synchronized.
    private val focusReleaser = object : UtteranceProgressListener() {
        override fun onStart(utteranceId: String?) = Unit
        override fun onDone(utteranceId: String?) = releaseFocus(all = false)
        @Deprecated("Deprecated in Java")
        override fun onError(utteranceId: String?) = releaseFocus(all = false)
        override fun onError(utteranceId: String?, errorCode: Int) = releaseFocus(all = false)
        override fun onStop(utteranceId: String?, interrupted: Boolean) = releaseFocus(all = false)
    }

    private fun buzz(millis: Long) {
        val v = vibrator ?: return
        runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                v.vibrate(VibrationEffect.createOneShot(millis, VibrationEffect.DEFAULT_AMPLITUDE))
            } else {
                @Suppress("DEPRECATION")
                v.vibrate(millis)
            }
        }
    }

    private companion object {
        const val SHORT_MS = 120L
        const val START_MS = 250L
        const val SPLIT_MS = 400L
        const val FINISH_MS = 600L
    }
}

/**
 * A duration as it should be *said*: "four minutes ten", not "4:10".
 *
 * A TTS engine reading "4:10" says "four ten" at best and "four colon one zero"
 * at worst, and neither is a time.
 */
internal fun spokenClock(millis: Long): String {
    val total = millis / 1000
    val hours = total / 3600
    val minutes = (total % 3600) / 60
    val seconds = total % 60
    return buildString {
        if (hours > 0) append("$hours hour${if (hours == 1L) "" else "s"} ")
        if (minutes > 0) append("$minutes minute${if (minutes == 1L) "" else "s"} ")
        if (seconds > 0 || (hours == 0L && minutes == 0L)) {
            append("$seconds second${if (seconds == 1L) "" else "s"}")
        }
    }.trim()
}
